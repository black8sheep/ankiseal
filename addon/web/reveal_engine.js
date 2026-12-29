/**
 * Sealed Art — Anti-Spoiler HTML5 Canvas Reveal Engine
 * Zero external dependencies. Deterministic per-seed rendering for Anki & web preview.
 */
(function (global) {
  "use strict";

  function mulberry32(seed) {
    let a = seed >>> 0;
    return function () {
      a |= 0;
      a = (a + 0x6d2b79f5) | 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function hashCoord(seed, x, y, depth) {
    let h = seed ^ Math.imul(x + 17, 374761393) ^ Math.imul(y + 31, 668265263) ^ Math.imul(depth + 7, 2147483647);
    h = Math.imul(h ^ (h >>> 13), 1274126177);
    return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
  }

  function clamp01(v) {
    return v < 0 ? 0 : v > 1 ? 1 : v;
  }

  function smoothstep(edge0, edge1, x) {
    const t = clamp01((x - edge0) / (edge1 - edge0 || 1e-6));
    return t * t * (3 - 2 * t);
  }

  /**
   * Precompute color sampling and anti-spoiler importance map for an image.
   * Returns a cached analysis object so dragging sliders / redrawing is instantaneous.
   */
  function analyzeImage(img, targetW, targetH) {
    const w = Math.max(64, Math.round(targetW));
    const h = Math.max(64, Math.round(targetH));

    const srcCanvas = document.createElement("canvas");
    srcCanvas.width = w;
    srcCanvas.height = h;
    const sctx = srcCanvas.getContext("2d", { willReadFrequently: true });
    sctx.drawImage(img, 0, 0, w, h);
    const imgData = sctx.getImageData(0, 0, w, h).data;

    // Coarse grayscale & gradient map for anti-spoiler weighting
    const mw = 64;
    const mh = 64;
    const mapCanvas = document.createElement("canvas");
    mapCanvas.width = mw;
    mapCanvas.height = mh;
    const mctx = mapCanvas.getContext("2d", { willReadFrequently: true });
    mctx.drawImage(srcCanvas, 0, 0, mw, mh);
    const md = mctx.getImageData(0, 0, mw, mh).data;

    const lum = new Float32Array(mw * mh);
    for (let i = 0; i < mw * mh; i++) {
      const o = i * 4;
      lum[i] = (0.299 * md[o] + 0.587 * md[o + 1] + 0.114 * md[o + 2]) / 255;
    }

    // Gradient magnitude + soft center bias = "subject likeliness"
    const importance = new Float32Array(mw * mh);
    let maxImp = 1e-6;
    for (let y = 0; y < mh; y++) {
      for (let x = 0; x < mw; x++) {
        const xm = Math.max(0, x - 1);
        const xp = Math.min(mw - 1, x + 1);
        const ym = Math.max(0, y - 1);
        const yp = Math.min(mh - 1, y + 1);
        const gx = lum[y * mw + xp] - lum[y * mw + xm];
        const gy = lum[yp * mw + x] - lum[ym * mw + x];
        const edge = Math.min(1, Math.hypot(gx, gy) * 2.2);

        const nx = (x + 0.5) / mw - 0.5;
        const ny = (y + 0.5) / mh - 0.5;
        const dist = Math.hypot(nx * 1.15, ny * 1.05); // 0 at center, ~0.78 at corner
        const centerBias = clamp01(1 - dist / 0.68);

        const imp = 0.58 * centerBias + 0.42 * edge;
        importance[y * mw + x] = imp;
        if (imp > maxImp) maxImp = imp;
      }
    }
    for (let i = 0; i < importance.length; i++) {
      importance[i] /= maxImp;
    }

    // Build integral RGB sums for instant O(1) average color lookup per tile
    const stride = w + 1;
    const sumR = new Float64Array(stride * (h + 1));
    const sumG = new Float64Array(stride * (h + 1));
    const sumB = new Float64Array(stride * (h + 1));

    for (let y = 0; y < h; y++) {
      let rowR = 0;
      let rowG = 0;
      let rowB = 0;
      const rowOff = (y + 1) * stride;
      const prevOff = y * stride;
      for (let x = 0; x < w; x++) {
        const o = (y * w + x) * 4;
        rowR += imgData[o];
        rowG += imgData[o + 1];
        rowB += imgData[o + 2];
        sumR[rowOff + x + 1] = sumR[prevOff + x + 1] + rowR;
        sumG[rowOff + x + 1] = sumG[prevOff + x + 1] + rowG;
        sumB[rowOff + x + 1] = sumB[prevOff + x + 1] + rowB;
      }
    }

    function avgColor(x0, y0, x1, y1) {
      const ix0 = Math.max(0, Math.min(w - 1, Math.floor(x0)));
      const iy0 = Math.max(0, Math.min(h - 1, Math.floor(y0)));
      const ix1 = Math.max(ix0 + 1, Math.min(w, Math.ceil(x1)));
      const iy1 = Math.max(iy0 + 1, Math.min(h, Math.ceil(y1)));
      const area = Math.max(1, (ix1 - ix0) * (iy1 - iy0));

      const a = iy0 * stride + ix0;
      const b = iy0 * stride + ix1;
      const c = iy1 * stride + ix0;
      const d = iy1 * stride + ix1;
      const r = Math.round((sumR[d] - sumR[b] - sumR[c] + sumR[a]) / area);
      const g = Math.round((sumG[d] - sumG[b] - sumG[c] + sumG[a]) / area);
      const bl = Math.round((sumB[d] - sumB[b] - sumB[c] + sumB[a]) / area);
      return [r, g, bl];
    }

    function avgImportance(x0, y0, x1, y1) {
      const mx0 = Math.max(0, Math.min(mw - 1, Math.floor((x0 / w) * mw)));
      const my0 = Math.max(0, Math.min(mh - 1, Math.floor((y0 / h) * mh)));
      const mx1 = Math.max(mx0 + 1, Math.min(mw, Math.ceil((x1 / w) * mw)));
      const my1 = Math.max(my0 + 1, Math.min(mh, Math.ceil((y1 / h) * mh)));
      let sum = 0;
      let count = 0;
      for (let yy = my0; yy < my1; yy++) {
        for (let xx = mx0; xx < mx1; xx++) {
          sum += importance[yy * mw + xx];
          count++;
        }
      }
      return count ? sum / count : 0.5;
    }

    // Subtle paper grain canvas tile
    const grainCanvas = document.createElement("canvas");
    grainCanvas.width = 128;
    grainCanvas.height = 128;
    const gctx = grainCanvas.getContext("2d");
    const gData = gctx.createImageData(128, 128);
    const rng = mulberry32(99173);
    for (let i = 0; i < 128 * 128; i++) {
      const v = Math.floor(110 + rng() * 35);
      const o = i * 4;
      gData.data[o] = v;
      gData.data[o + 1] = v - 2;
      gData.data[o + 2] = v - 6;
      gData.data[o + 3] = 28;
    }
    gctx.putImageData(gData, 0, 0);

    return { srcCanvas, w, h, avgColor, avgImportance, importance, mw, mh, grainCanvas };
  }

  /**
   * Draw kintsugi gold lacquer veins proportional to relearned lapses.
   * Deliberately capped and delicate so mistakes feel precious, never cluttered.
   */
  function drawKintsugi(ctx, w, h, seed, relearnedLapses, progress) {
    if (!relearnedLapses || relearnedLapses <= 0 || progress <= 0.02) return;

    const veinCount = Math.min(18, Math.max(1, Math.round(Math.log2(relearnedLapses + 1) * 2.6)));
    const rng = mulberry32((seed ^ 0x5f3759df) >>> 0);
    const revealFactor = clamp01(0.35 + progress * 0.65);

    ctx.save();
    ctx.lineCap = "round";
    ctx.lineJoin = "round";

    for (let v = 0; v < veinCount; v++) {
      const edge = Math.floor(rng() * 4);
      let x = 0;
      let y = 0;
      let angle = 0;
      if (edge === 0) { x = rng() * w; y = 0; angle = Math.PI * 0.5 + (rng() - 0.5) * 0.8; }
      else if (edge === 1) { x = w; y = rng() * h; angle = Math.PI + (rng() - 0.5) * 0.8; }
      else if (edge === 2) { x = rng() * w; y = h; angle = -Math.PI * 0.5 + (rng() - 0.5) * 0.8; }
      else { x = 0; y = rng() * h; angle = (rng() - 0.5) * 0.8; }

      const maxSteps = Math.floor((6 + rng() * 11) * revealFactor);
      const pts = [[x, y]];
      const branches = [];

      for (let s = 0; s < maxSteps; s++) {
        const stepLen = Math.min(w, h) * (0.025 + rng() * 0.032);
        angle += (rng() - 0.5) * 0.72;
        x += Math.cos(angle) * stepLen;
        y += Math.sin(angle) * stepLen;
        pts.push([x, y]);

        if (s > 1 && s < maxSteps - 1 && rng() < 0.28) {
          const bPts = [[x, y]];
          let bx = x;
          let by = y;
          let bAngle = angle + (rng() < 0.5 ? -1 : 1) * (0.45 + rng() * 0.65);
          const bLen = 2 + Math.floor(rng() * 4);
          for (let bs = 0; bs < bLen; bs++) {
            const sl = Math.min(w, h) * (0.018 + rng() * 0.02);
            bAngle += (rng() - 0.5) * 0.55;
            bx += Math.cos(bAngle) * sl;
            by += Math.sin(bAngle) * sl;
            bPts.push([bx, by]);
          }
          branches.push(bPts);
        }
      }

      const drawPath = (path) => {
        ctx.beginPath();
        ctx.moveTo(path[0][0], path[0][1]);
        for (let i = 1; i < path.length; i++) {
          ctx.lineTo(path[i][0], path[i][1]);
        }
      };

      const grad = ctx.createLinearGradient(0, 0, w, h);
      grad.addColorStop(0, "rgba(184, 134, 11, 0.88)");
      grad.addColorStop(0.35, "rgba(246, 214, 122, 0.96)");
      grad.addColorStop(0.65, "rgba(255, 240, 184, 0.92)");
      grad.addColorStop(1, "rgba(196, 146, 28, 0.88)");

      const baseWidth = Math.max(1.1, Math.min(w, h) * 0.0029);

      // Subtle dark recess beneath gold so it reads on bright art
      ctx.strokeStyle = "rgba(38, 26, 8, 0.34)";
      ctx.lineWidth = baseWidth + 1.4;
      drawPath(pts);
      ctx.stroke();
      for (const b of branches) {
        ctx.lineWidth = baseWidth * 0.65 + 1.0;
        drawPath(b);
        ctx.stroke();
      }

      // Metallic gold seam
      ctx.strokeStyle = grad;
      ctx.lineWidth = baseWidth;
      drawPath(pts);
      ctx.stroke();
      for (const b of branches) {
        ctx.lineWidth = baseWidth * 0.55;
        drawPath(b);
        ctx.stroke();
      }
    }

    ctx.restore();
  }

  /**
   * Render mosaic/quadtree modes (anti_spoiler & quadtree).
   */
  function renderQuadtreeMode(ctx, analysis, options) {
    const { w, h, srcCanvas, avgColor, avgImportance, grainCanvas } = analysis;
    const progress = clamp01(options.progress);
    const seed = options.seed || 1;
    const antiSpoiler = options.mode === "anti_spoiler";
    const spoilerStrength = clamp01(options.spoilerStrength !== undefined ? options.spoilerStrength : 0.78);

    // At 100%, render crisp original directly
    if (progress >= 0.999) {
      ctx.drawImage(srcCanvas, 0, 0, w, h);
      return;
    }

    // Smooth curve keeps early stages painterly and pushes the "click" toward 65-90%
    const maxDepth = antiSpoiler ? 7 : 6;
    const shaped = antiSpoiler ? Math.pow(progress, 1.38) : Math.pow(progress, 1.05);

    const leaves = [];

    function subdivide(x, y, cw, ch, depth) {
      const imp = avgImportance(x, y, x + cw, y + ch);
      const jitter = hashCoord(seed, Math.floor(x), Math.floor(y), depth);
      const isClueShard = antiSpoiler && depth >= 2 && jitter > 0.92;

      // Delay center/high-detail cells when anti-spoiler is enabled
      const delay = antiSpoiler
        ? (isClueShard ? -0.14 : imp * 0.34 * spoilerStrength)
        : 0;

      // Thresholds per depth level
      const baseThresh = (depth + 0.35) / (maxDepth + 0.85);
      const splitThreshold = baseThresh + delay + (jitter - 0.5) * 0.19;

      const minDim = Math.min(cw, ch);
      const canSplit = depth < maxDepth && minDim >= 8;

      if (canSplit && shaped > splitThreshold) {
        const hw = cw / 2;
        const hh = ch / 2;
        subdivide(x, y, hw, hh, depth + 1);
        subdivide(x + hw, y, cw - hw, hh, depth + 1);
        subdivide(x, y + hh, hw, ch - hh, depth + 1);
        subdivide(x + hw, y + hh, cw - hw, ch - hh, depth + 1);
      } else {
        leaves.push({ x, y, cw, ch, depth, imp, jitter, isClueShard });
      }
    }

    // Seed with a 2x2 root split so 0% is calm abstract color blocks instead of a single flat box
    const rw = w / 2;
    const rh = h / 2;
    subdivide(0, 0, rw, rh, 0);
    subdivide(rw, 0, w - rw, rh, 0);
    subdivide(0, rh, rw, h - rh, 0);
    subdivide(rw, rh, w - rw, h - rh, 0);

    // Fill warm archival backdrop
    ctx.fillStyle = "#f2ece1";
    ctx.fillRect(0, 0, w, h);

    // Subtle veil fades as artwork finishes
    const veilAlpha = (1 - smoothstep(0.55, 0.99, progress)) * (antiSpoiler ? 0.18 : 0.08);
    const edgeAlpha = (1 - smoothstep(0.72, 0.99, progress)) * 0.22;

    for (const leaf of leaves) {
      const { x, y, cw, ch, depth, imp, jitter, isClueShard } = leaf;
      // Reveal crisp original image inside tiny deep cells OR rare late clue shards
      const sharpThresh = antiSpoiler
        ? 0.42 + imp * 0.42 * spoilerStrength + (jitter - 0.5) * 0.14
        : 0.30 + (jitter - 0.5) * 0.16;

      const isSharpLeaf =
        depth >= maxDepth - 1 &&
        progress > sharpThresh &&
        (!antiSpoiler || progress > 0.24 || isClueShard);

      if (isSharpLeaf) {
        ctx.drawImage(srcCanvas, x, y, cw, ch, x, y, cw, ch);
      } else {
        const [r, g, b] = avgColor(x, y, x + cw, y + ch);
        // Gently mute colors at very low progress so it feels like frosted pigment under glass
        const desat = antiSpoiler ? (1 - smoothstep(0.05, 0.72, progress)) * 0.38 : 0.12 * (1 - progress);
        const lum = 0.299 * r + 0.587 * g + 0.114 * b;
        const warmPaperR = 232;
        const warmPaperG = 225;
        const warmPaperB = 212;
        const mr = Math.round((r * (1 - desat) + lum * desat) * (1 - veilAlpha) + warmPaperR * veilAlpha);
        const mg = Math.round((g * (1 - desat) + lum * desat) * (1 - veilAlpha) + warmPaperG * veilAlpha);
        const mb = Math.round((b * (1 - desat) + lum * desat) * (1 - veilAlpha) + warmPaperB * veilAlpha);

        ctx.fillStyle = `rgb(${mr},${mg},${mb})`;
        ctx.fillRect(x, y, cw + 0.6, ch + 0.6);
      }

      if (edgeAlpha > 0.015 && cw > 5 && ch > 5) {
        ctx.strokeStyle = `rgba(244, 238, 226, ${edgeAlpha.toFixed(3)})`;
        ctx.lineWidth = depth <= 2 ? 1.4 : 0.7;
        ctx.strokeRect(x + 0.5, y + 0.5, cw - 1, ch - 1);
      }
    }

    // Soft crossfade into original during the final 10%
    if (progress > 0.88) {
      ctx.save();
      ctx.globalAlpha = smoothstep(0.88, 1.0, progress);
      ctx.drawImage(srcCanvas, 0, 0, w, h);
      ctx.restore();
    }

    // Tactile paper grain overlay
    const grainAlpha = (1 - smoothstep(0.75, 1.0, progress)) * 0.48;
    if (grainAlpha > 0.02) {
      ctx.save();
      ctx.globalAlpha = grainAlpha;
      const pattern = ctx.createPattern(grainCanvas, "repeat");
      if (pattern) {
        ctx.fillStyle = pattern;
        ctx.fillRect(0, 0, w, h);
      }
      ctx.restore();
    }
  }

  /**
   * Render fresco/plaster restoration mode: organic soft-edged excavation patches.
   */
  function renderPlasterMode(ctx, analysis, options) {
    const { w, h, srcCanvas, avgImportance, grainCanvas } = analysis;
    const progress = clamp01(options.progress);
    const seed = options.seed || 1;
    const spoilerStrength = clamp01(options.spoilerStrength !== undefined ? options.spoilerStrength : 0.78);

    if (progress >= 0.999) {
      ctx.drawImage(srcCanvas, 0, 0, w, h);
      return;
    }

    // Draw full artwork first, then layer the plaster mask on top
    ctx.drawImage(srcCanvas, 0, 0, w, h);

    const maskCanvas = document.createElement("canvas");
    maskCanvas.width = w;
    maskCanvas.height = h;
    const mctx = maskCanvas.getContext("2d");

    // Warm archival fresco plaster base
    const grad = mctx.createRadialGradient(w * 0.45, h * 0.4, w * 0.08, w * 0.5, h * 0.5, Math.max(w, h) * 0.85);
    grad.addColorStop(0, "#ede6d8");
    grad.addColorStop(0.6, "#dfd5c3");
    grad.addColorStop(1, "#cbc0ab");
    mctx.fillStyle = grad;
    mctx.fillRect(0, 0, w, h);

    // Subtle plaster texture
    const pattern = mctx.createPattern(grainCanvas, "repeat");
    if (pattern) {
      mctx.save();
      mctx.globalAlpha = 0.85;
      mctx.fillStyle = pattern;
      mctx.fillRect(0, 0, w, h);
      mctx.restore();
    }

    // Faint crack lines on unexcavated plaster for gallery feel
    const crackRng = mulberry32((seed ^ 0x13579bdf) >>> 0);
    mctx.save();
    mctx.strokeStyle = "rgba(120, 108, 88, 0.16)";
    mctx.lineWidth = 1;
    for (let i = 0; i < 6; i++) {
      let cx = crackRng() * w;
      let cy = crackRng() * h;
      let a = crackRng() * Math.PI * 2;
      mctx.beginPath();
      mctx.moveTo(cx, cy);
      for (let s = 0; s < 10; s++) {
        a += (crackRng() - 0.5) * 0.6;
        cx += Math.cos(a) * Math.min(w, h) * 0.05;
        cy += Math.sin(a) * Math.min(w, h) * 0.05;
        mctx.lineTo(cx, cy);
      }
      mctx.stroke();
    }
    mctx.restore();

    // Carve out soft brush-stroke excavation blotches (edge-first, center last)
    const rng = mulberry32(seed);
    const totalBlotches = 190;
    const candidates = [];
    for (let i = 0; i < totalBlotches; i++) {
      const bx = rng() * w;
      const by = rng() * h;
      const br = Math.min(w, h) * (0.045 + rng() * 0.085);
      const imp = avgImportance(bx - br * 0.5, by - br * 0.5, bx + br * 0.5, by + br * 0.5);
      const score = rng() * (1 - 0.58 * spoilerStrength) + imp * (0.68 * spoilerStrength);
      candidates.push({ bx, by, br, score });
    }
    candidates.sort((a, b) => a.score - b.score);

    const activeCount = Math.floor(Math.pow(progress, 0.92) * totalBlotches);
    mctx.globalCompositeOperation = "destination-out";

    for (let i = 0; i < activeCount; i++) {
      const { bx, by, br } = candidates[i];
      const feather = mctx.createRadialGradient(bx, by, br * 0.2, bx, by, br);
      feather.addColorStop(0, "rgba(0,0,0,1)");
      feather.addColorStop(0.68, "rgba(0,0,0,0.88)");
      feather.addColorStop(1, "rgba(0,0,0,0)");
      mctx.fillStyle = feather;
      mctx.beginPath();
      mctx.arc(bx, by, br, 0, Math.PI * 2);
      mctx.fill();
    }

    // Smooth final lift between 86% and 100%
    ctx.save();
    ctx.globalAlpha = 1 - smoothstep(0.86, 1.0, progress);
    ctx.drawImage(maskCanvas, 0, 0);
    ctx.restore();
  }

  /**
   * Primary render entry point.
   */
  function renderReveal(canvas, analysis, options) {
    const opts = Object.assign(
      {
        progress: 0,
        mode: "anti_spoiler",
        seed: 1,
        kintsugi: true,
        relearnedLapses: 0,
        spoilerStrength: 0.78,
      },
      options || {}
    );

    if (canvas.width !== analysis.w || canvas.height !== analysis.h) {
      canvas.width = analysis.w;
      canvas.height = analysis.h;
    }

    const ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, analysis.w, analysis.h);

    if (opts.mode === "plaster") {
      renderPlasterMode(ctx, analysis, opts);
    } else {
      renderQuadtreeMode(ctx, analysis, opts);
    }

    if (opts.kintsugi && opts.relearnedLapses > 0) {
      drawKintsugi(ctx, analysis.w, analysis.h, opts.seed, opts.relearnedLapses, clamp01(opts.progress));
    }
  }

  global.SealedArtEngine = {
    analyzeImage,
    renderReveal,
    mulberry32,
  };
})(window);
