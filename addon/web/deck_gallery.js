/**
 * AnkiSeal — Embedded Customizable Gallery Wall (Deck Browser)
 * Strictly scoped to #akg-root / .akg-* classes so it never interferes with Anki's deck table.
 */
(function (global) {
  "use strict";

  function sendCmd(name, payload) {
    const msg =
      payload !== undefined
        ? "sealed_art_wall:" + name + ":" + JSON.stringify(payload)
        : "sealed_art_wall:" + name;
    if (typeof global.pycmd === "function") {
      global.pycmd(msg);
    }
  }

  function mountGallery(data, options) {
    const editable = !!(options && options.editable);
    const root = document.getElementById("akg-root");
    if (!root || !global.SealedArtEngine) return;

    const wall = document.getElementById("akg-wall");
    const surface = document.getElementById("akg-surface");
    const dock = document.getElementById("akg-dock");
    const dockTitle = document.getElementById("akg-dock-title");
    const frameSelect = document.getElementById("akg-frame-select");
    const wallSelect = document.getElementById("akg-wall-select");
    const emptyEl = document.getElementById("akg-empty");
    const btnSpotlight = document.getElementById("akg-btn-spotlight");
    const btnSnap = document.getElementById("akg-btn-snap");
    const btnHeight = document.getElementById("akg-btn-height");

    let items = (data && data.items) || [];
    let customBgUrl = (data && data.customBgUrl) || "";
    let prefs = Object.assign(
      { wall: "charcoal", spotlight: true, snap: false, home_locked: false, text_font: "sans", text_color: "" },
      (data && data.prefs) || {}
    );
    const TEXT_FONT_STACKS = {
      sans: '-apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif',
      rounded: 'ui-rounded, "SF Pro Rounded", "Arial Rounded MT Bold", sans-serif',
      serif: 'Georgia, "Times New Roman", serif',
      editorial: '"Baskerville", "Palatino", serif',
      mono: '"Courier New", ui-monospace, monospace',
      display: 'Impact, "Arial Black", sans-serif',
      marker: '"Marker Felt", "Comic Sans MS", cursive',
    };
    function hexToRgb(hex) {
      if (!/^#[0-9a-fA-F]{6}$/.test(hex || "")) return null;
      return {
        r: parseInt(hex.slice(1, 3), 16),
        g: parseInt(hex.slice(3, 5), 16),
        b: parseInt(hex.slice(5, 7), 16),
      };
    }
    function applyPlaqueText() {
      const fontKey = TEXT_FONT_STACKS[prefs.text_font] ? prefs.text_font : "sans";
      wall.style.setProperty("--akg-plaque-font", TEXT_FONT_STACKS[fontKey]);
      const hex = (prefs.text_color || "").trim().toLowerCase();
      const rgb = hexToRgb(hex);
      if (rgb) {
        wall.style.setProperty("--akg-plaque-color", hex);
        wall.style.setProperty("--akg-plaque-muted", "rgba(" + rgb.r + ", " + rgb.g + ", " + rgb.b + ", 0.80)");
        const lum = (0.299 * rgb.r + 0.587 * rgb.g + 0.114 * rgb.b) / 255;
        wall.style.setProperty("--akg-plaque-shadow", lum < 0.45 ? "none" : "0 1px 6px rgba(0, 0, 0, 0.52)");
      } else {
        wall.style.removeProperty("--akg-plaque-color");
        wall.style.removeProperty("--akg-plaque-muted");
        wall.style.removeProperty("--akg-plaque-shadow");
      }
    }
    const lockBtn = document.getElementById("akg-btn-lock");
    const ICON_LOCK =
      '<svg width="11" height="11" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<rect x="3" y="7" width="10" height="7" rx="1.5"/><path d="M5 7V5a3 3 0 0 1 6 0v2"/></svg>';
    const ICON_UNLOCK =
      '<svg width="11" height="11" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<rect x="3" y="7" width="10" height="7" rx="1.5"/><path d="M5 7V5a3 3 0 0 1 5.6-1.5"/></svg>';
    function isHomeLocked() {
      return !editable && !!prefs.home_locked;
    }
    function applyLockUI() {
      if (editable) return;
      const locked = !!prefs.home_locked;
      root.classList.toggle("akg-locked", locked);
      wall.style.overflow = locked ? "hidden" : "auto";
      if (lockBtn) {
        lockBtn.classList.toggle("akg-active", locked);
        lockBtn.innerHTML = locked ? ICON_LOCK : ICON_UNLOCK;
        lockBtn.title = locked
          ? "Locked — click to unlock dragging and resizing"
          : "Unlocked — click to lock the gallery in place";
      }
    }
    const barEl = document.getElementById("akg-bar");
    function updateBarLayout() {
      if (!barEl) return;
      const w = barEl.clientWidth || 0;
      barEl.classList.toggle("akg-xs", w > 0 && w < 440);
      barEl.classList.toggle("akg-xxs", w > 0 && w < 350);
      const groups = barEl.querySelectorAll(":scope > .akg-group");
      if (groups.length >= 2) {
        barEl.classList.remove("akg-wrapped");
        const wrapped = Math.abs(groups[0].offsetTop - groups[1].offsetTop) > 6;
        barEl.classList.toggle("akg-wrapped", wrapped);
      }
    }
    if (barEl && typeof ResizeObserver !== "undefined") {
      new ResizeObserver(updateBarLayout).observe(barEl);
    }
    setTimeout(updateBarLayout, 0);
    let activeId = (data && data.activeId) || null;
    let selectedId = editable ? activeId || (items[0] ? items[0].id : null) : null;
    let maxZ = items.reduce((m, it) => Math.max(m, it.zIndex || 0), 1);
    let isTall = false;
    let relZoom = 1.0;     // 1.0 (100%) always means "all artwork fits as a whole"
    let baseFitZoom = 1.0; // Computed CSS scale for fitting all artworks cleanly
    let zoom = 1.0;        // Effective CSS scale = baseFitZoom * relZoom
    const canvasMap = new Map();
    const zoomResetBtn = document.getElementById("akg-btn-zoom-reset");

    function getArtworkBounds() {
      if (!items.length) return null;
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      items.forEach((it, idx) => {
        const px = it.posX !== null && it.posX !== undefined ? it.posX : 48 + (idx % 3) * 285;
        const py = it.posY !== null && it.posY !== undefined ? it.posY : 44 + Math.floor(idx / 3) * 300;
        const sc = it.scale || 1;
        // Include frame padding + plaque height so nothing ever clips at 100%
        const w = 264 * sc;
        const h = 365 * sc;
        minX = Math.min(minX, px - 16);
        minY = Math.min(minY, py - 16);
        maxX = Math.max(maxX, px + w + 16);
        maxY = Math.max(maxY, py + h + 16);
      });
      return { minX, minY, maxX, maxY };
    }

    function computeFitScale() {
      const b = getArtworkBounds();
      if (!b) return 1.0;
      const pad = 28;
      const contentW = Math.max(200, (b.maxX - b.minX) + pad * 2);
      const contentH = Math.max(200, (b.maxY - b.minY) + pad * 2);
      const vw = Math.max(220, wall.clientWidth || 800);
      const vh = Math.max(160, wall.clientHeight || 440);
      return Math.max(0.18, Math.min(1.8, Math.min(vw / contentW, vh / contentH)));
    }

    function updateZoomLabel() {
      if (zoomResetBtn) zoomResetBtn.textContent = Math.round(relZoom * 100) + "%";
    }

    const WALL_TILE_SIZES = {
      wood: [960, 546],
      charcoal: [640, 640],
      modern_gallery: [640, 640],
      linen: [512, 512],
      glass: [640, 480],
      marble: [640, 640],
      sage: [640, 640],
      terracotta: [640, 640],
      cork: [512, 512],
    };

    function syncBackground() {
      const w = prefs.wall || "charcoal";
      const sx = -Math.round(wall.scrollLeft);
      const sy = -Math.round(wall.scrollTop);
      const tile = WALL_TILE_SIZES[w];
      if (tile) {
        wall.style.backgroundSize = Math.max(80, Math.round(tile[0] * zoom)) + "px " + Math.max(80, Math.round(tile[1] * zoom)) + "px";
        wall.style.backgroundPosition = sx + "px " + sy + "px";
      } else if (w === "custom" || w === "botanical") {
        wall.style.backgroundSize = "cover";
        wall.style.backgroundPosition = "center";
      } else {
        wall.style.backgroundSize = "";
        wall.style.backgroundPosition = "";
      }
    }

    function updateSurfaceSize() {
      let maxRight = 1400;
      let maxBottom = 900;
      items.forEach((it) => {
        const sc = it.scale || 1;
        maxRight = Math.max(maxRight, (it.posX || 0) + 320 * sc + 600);
        maxBottom = Math.max(maxBottom, (it.posY || 0) + 400 * sc + 500);
      });
      const vw = Math.ceil((wall.clientWidth || 800) / Math.max(zoom, 0.35));
      const vh = Math.ceil((wall.clientHeight || 500) / Math.max(zoom, 0.35));
      surface.style.width = Math.max(maxRight, vw + 400) + "px";
      surface.style.height = Math.max(maxBottom, vh + 300) + "px";
    }

    let saveViewTimer = null;
    function scheduleSaveHomeView() {
      if (editable) return;
      clearTimeout(saveViewTimer);
      saveViewTimer = setTimeout(() => {
        sendCmd("prefs", {
          home_scroll_x: Math.round(wall.scrollLeft),
          home_scroll_y: Math.round(wall.scrollTop),
          home_zoom: Math.round(relZoom * 100) / 100,
        });
      }, 180);
    }

    function setZoom(nextRelZoom, anchorClientX, anchorClientY, skipSave) {
      const clampedRel = Math.max(0.35, Math.min(3.0, Math.round(nextRelZoom * 100) / 100));
      const nextActual = baseFitZoom * clampedRel;
      if (clampedRel === relZoom && Math.abs(nextActual - zoom) < 0.001) {
        syncBackground();
        return;
      }

      const rect = wall.getBoundingClientRect();
      const px = (anchorClientX !== undefined ? anchorClientX - rect.left : wall.clientWidth / 2) + wall.scrollLeft;
      const py = (anchorClientY !== undefined ? anchorClientY - rect.top : wall.clientHeight / 2) + wall.scrollTop;
      const worldX = px / Math.max(zoom, 0.01);
      const worldY = py / Math.max(zoom, 0.01);

      relZoom = clampedRel;
      zoom = nextActual;
      surface.style.transformOrigin = "0 0";
      surface.style.transform = "scale(" + zoom + ")";
      updateSurfaceSize();
      updateZoomLabel();

      const offX = anchorClientX !== undefined ? anchorClientX - rect.left : wall.clientWidth / 2;
      const offY = anchorClientY !== undefined ? anchorClientY - rect.top : wall.clientHeight / 2;
      wall.scrollLeft = Math.max(0, worldX * zoom - offX);
      wall.scrollTop = Math.max(0, worldY * zoom - offY);
      syncBackground();
      if (!skipSave) scheduleSaveHomeView();
    }

    function fitAllItemsInView() {
      baseFitZoom = computeFitScale();
      relZoom = 1.0;
      zoom = baseFitZoom;
      surface.style.transformOrigin = "0 0";
      surface.style.transform = "scale(" + zoom + ")";
      updateSurfaceSize();
      updateZoomLabel();

      const b = getArtworkBounds();
      if (!b) {
        wall.scrollLeft = 0;
        wall.scrollTop = 0;
        syncBackground();
        return;
      }
      const vw = Math.max(220, wall.clientWidth || 800);
      const vh = Math.max(160, wall.clientHeight || 440);
      const centerX = (b.minX + b.maxX) / 2;
      const centerY = (b.minY + b.maxY) / 2;
      wall.scrollLeft = Math.max(0, centerX * zoom - vw / 2);
      wall.scrollTop = Math.max(0, centerY * zoom - vh / 2);
      syncBackground();
    }

    function applyPrefs() {
      wall.dataset.wall = prefs.wall;
      const wallWrap = document.getElementById("akg-wall-wrap");
      if (wallWrap) wallWrap.dataset.wall = prefs.wall;
      wall.dataset.spotlight = prefs.spotlight ? "true" : "false";
      wall.dataset.snap = prefs.snap ? "true" : "false";
      if (!editable) {
        root.classList.toggle("akg-minimized", !!prefs.home_minimized);
        root.classList.toggle("akg-header-hidden", !!prefs.home_header_hidden);
      }
      if (btnSpotlight) btnSpotlight.classList.toggle("akg-active", !!prefs.spotlight);
      if (btnSnap) btnSnap.classList.toggle("akg-active", editable && !!prefs.snap);
      if (wallSelect) {
        wallSelect.value = prefs.wall;
      }
      if (prefs.wall === "custom" && customBgUrl) {
        wall.style.backgroundImage = 'linear-gradient(rgba(12,10,9,0.20), rgba(12,10,9,0.28)), url("' + customBgUrl + '")';
      } else {
        wall.style.backgroundImage = "";
      }
      surface.style.backgroundImage = "";
      applyPlaqueText();
      applyLockUI();
      syncBackground();
    }

    function snapVal(v) {
      return prefs.snap ? Math.round(v / 24) * 24 : Math.round(v);
    }

    function findItem(id) {
      return items.find((i) => i.id === id) || null;
    }

    function selectItem(id) {
      selectedId = id;
      surface.querySelectorAll(".akg-piece").forEach((el) => {
        el.classList.toggle("akg-piece-selected", el.dataset.id === id);
      });
      const it = findItem(id);
      if (!dock) return;
      if (!it || !editable) {
        dock.classList.add("akg-hidden");
        return;
      }
      dock.classList.remove("akg-hidden");
      if (dockTitle) dockTitle.textContent = "From " + it.sender + " (" + it.pct + "%)";
      if (frameSelect) frameSelect.value = it.frameStyle || "cream";
    }

    function separateHomePieces() {
      if (items.length < 2) return false;
      const g = 28;
      let changed = false;
      function hbox(it) {
        const sc = it.scale || 1;
        const rotRad = ((it.rotation || 0) * Math.PI) / 180;
        const uw = 248;
        const uh = (it._renderH || 220) + 92;
        const w0 = uw * sc;
        const h0 = uh * sc;
        const bw = Math.abs(w0 * Math.cos(rotRad)) + Math.abs(h0 * Math.sin(rotRad));
        const bh = Math.abs(w0 * Math.sin(rotRad)) + Math.abs(h0 * Math.cos(rotRad));
        const cx = (it.posX || 0) + uw / 2;
        const cy = (it.posY || 0) + uh / 2;
        return { left: cx - bw / 2, top: cy - bh / 2, right: cx + bw / 2, bottom: cy + bh / 2, cx, cy };
      }
      for (let iter = 0; iter < 32; iter++) {
        let moved = false;
        for (let i = 0; i < items.length; i++) {
          for (let j = i + 1; j < items.length; j++) {
            const A = items[i], B = items[j];
            const a = hbox(A), b = hbox(B);
            if (!(a.left < b.right + g && a.right + g > b.left && a.top < b.bottom + g && a.bottom + g > b.top)) continue;
            moved = true; changed = true;
            const ox = Math.min(a.right + g - b.left, b.right + g - a.left);
            const oy = Math.min(a.bottom + g - b.top, b.bottom + g - a.top);
            if (ox <= oy) {
              const s = Math.ceil(ox / 2) + 1;
              if (a.cx <= b.cx) { A.posX -= s; B.posX += s; } else { A.posX += s; B.posX -= s; }
            } else {
              const s = Math.ceil(oy / 2) + 1;
              if (a.cy <= b.cy) { A.posY -= s; B.posY += s; } else { A.posY += s; B.posY -= s; }
            }
          }
        }
        if (!moved) break;
      }
      return changed;
    }

    function applyTransform(el, it) {
      el.style.left = Math.round(it.posX) + "px";
      el.style.top = Math.round(it.posY) + "px";
      el.style.zIndex = String(it.zIndex || 1);
      el.style.transform =
        "scale(" + (it.scale || 1) + ") rotate(" + (it.rotation || 0) + "deg)";
      const fbox = el.querySelector(".akg-frame-box");
      if (fbox) {
        fbox.className = "akg-frame-box akg-frame-" + (it.frameStyle || "cream");
      }
    }

    function renderPieces() {
      surface.querySelectorAll(".akg-piece").forEach((n) => n.remove());
      canvasMap.clear();

      if (!items.length) {
        if (emptyEl) emptyEl.style.display = "flex";
        if (dock) dock.classList.add("akg-hidden");
        return;
      }
      if (emptyEl) emptyEl.style.display = "none";

      items.forEach((it, idx) => {
        if (it.posX === null || it.posX === undefined) {
          it.posX = 56 + (idx % 3) * 320;
        }
        if (it.posY === null || it.posY === undefined) {
          it.posY = 48 + Math.floor(idx / 3) * 375;
        }
        if (!it.zIndex) it.zIndex = idx + 1;

        const piece = document.createElement("div");
        piece.className =
          "akg-piece" +
          (!editable ? " akg-readonly" : "") +
          (editable && it.id === selectedId ? " akg-piece-selected" : "");
        piece.dataset.id = it.id;

        const pin = document.createElement("div");
        pin.className = "akg-pin";
        piece.appendChild(pin);

        const fbox = document.createElement("div");
        fbox.className = "akg-frame-box akg-frame-" + (it.frameStyle || "cream");

        const canvas = document.createElement("canvas");
        canvas.width = 210;
        canvas.height = 160;
        fbox.appendChild(canvas);
        canvasMap.set(it.id, canvas);

        if (it.id === activeId) {
          const star = document.createElement("div");
          star.className = "akg-active-star";
          star.title = "Featured above";
          star.textContent = "★";
          fbox.appendChild(star);
        }

        const handle = document.createElement("div");
        handle.className = "akg-resize-handle";
        handle.title = "Drag to resize";
        fbox.appendChild(handle);

        piece.appendChild(fbox);

        const plaque = document.createElement("div");
        plaque.className = "akg-plaque";
        if (it.deckLabel) {
          const deckLine = document.createElement("span");
          deckLine.className = "akg-deck";
          deckLine.textContent = it.deckLabel;
          plaque.appendChild(deckLine);
        }
        if (it.isComplete) {
          if (it.secretMessage) {
            const sec = document.createElement("span");
            sec.className = "akg-secret";
            sec.textContent = it.secretMessage;
            plaque.appendChild(sec);
          }
        } else {
          const pctLine = document.createElement("span");
          pctLine.className = "akg-pct";
          pctLine.textContent = it.pct + "%";
          plaque.appendChild(pctLine);
        }
        piece.appendChild(plaque);

        applyTransform(piece, it);
        surface.appendChild(piece);

        const img = new Image();
        img.onload = function () {
          const maxDim = 680;
          const sc = Math.min(
            1,
            maxDim / Math.max(img.naturalWidth, img.naturalHeight)
          );
          const w = Math.max(120, Math.round(img.naturalWidth * sc));
          const h = Math.max(120, Math.round(img.naturalHeight * sc));
          it._renderH = Math.round(210 * (h / w));
          const analysis = global.SealedArtEngine.analyzeImage(img, w, h);
          global.SealedArtEngine.renderReveal(canvas, analysis, {
            progress: it.progress,
            mode: it.mode,
            seed: it.seed,
            kintsugi: it.kintsugi,
            relearnedLapses: it.relearnedLapses,
            spoilerStrength: 0.78,
          });
        };
        img.src = it.dataUrl;

        // Drag & resize only in editable mode
        if (editable) {
          piece.addEventListener("pointerdown", function (e) {
            if (e.target === handle) return;
            e.preventDefault();
            e.stopPropagation();
            maxZ += 1;
            it.zIndex = maxZ;
            selectItem(it.id);
            applyTransform(piece, it);
            piece.classList.add("akg-dragging");

            const startX = e.clientX;
            const startY = e.clientY;
            const origX = it.posX;
            const origY = it.posY;
            let moved = false;

            function onMove(ev) {
              moved = true;
              it.posX = Math.max(8, snapVal(origX + (ev.clientX - startX) / zoom));
              it.posY = Math.max(12, snapVal(origY + (ev.clientY - startY) / zoom));
              applyTransform(piece, it);
            }

            function onUp() {
              window.removeEventListener("pointermove", onMove);
              window.removeEventListener("pointerup", onUp);
              piece.classList.remove("akg-dragging");
              if (moved) {
                sendCmd("layout", {
                  id: it.id,
                  pos_x: it.posX,
                  pos_y: it.posY,
                  z_index: it.zIndex,
                });
              }
            }

            window.addEventListener("pointermove", onMove);
            window.addEventListener("pointerup", onUp);
          });

          handle.addEventListener("pointerdown", function (e) {
            e.preventDefault();
            e.stopPropagation();
            selectItem(it.id);
            const startX = e.clientX;
            const startScale = it.scale || 1;

            function onMove(ev) {
              const delta = (ev.clientX - startX) / (210 * zoom);
              it.scale = Math.max(
                0.55,
                Math.min(1.9, Math.round((startScale + delta) * 20) / 20)
              );
              applyTransform(piece, it);
            }

            function onUp() {
              window.removeEventListener("pointermove", onMove);
              window.removeEventListener("pointerup", onUp);
              sendCmd("layout", { id: it.id, scale: it.scale });
            }

            window.addEventListener("pointermove", onMove);
            window.addEventListener("pointerup", onUp);
          });
        }
      });

      if (editable) {
        if (selectedId && findItem(selectedId)) {
          selectItem(selectedId);
        } else {
          selectItem(items[0].id);
        }
      }
    }

    function arrange(kind) {
      if (!items.length) return;
      const vw = Math.max(520, wall.clientWidth - 48);
      const cols = Math.max(1, Math.min(3, Math.floor(vw / 270)));
      const layouts = [];

      items.forEach((it, idx) => {
        if (kind === "row") {
          const col = idx % cols;
          const row = Math.floor(idx / cols);
          const rowCount = Math.min(cols, items.length - row * cols);
          const totalW = rowCount * 265;
          const startX = Math.max(24, (wall.clientWidth - totalW) / 2);
          it.posX = Math.round(startX + col * 265);
          it.posY = Math.round(36 + row * 320);
          it.rotation = 0;
          it.scale = 1.0;
        } else if (kind === "salon") {
          const col = idx % cols;
          const row = Math.floor(idx / cols);
          it.posX = Math.round(44 + col * 258 + (row % 2 ? 24 : 0));
          it.posY = Math.round(32 + row * 280 + (col % 2 ? 30 : 0));
          it.rotation = 0;
          it.scale = idx === 0 ? 1.12 : idx % 3 === 1 ? 0.9 : 1.0;
        } else if (kind === "scatter") {
          const rng = global.SealedArtEngine.mulberry32(Date.now() + idx * 97);
          const col = idx % cols;
          const row = Math.floor(idx / cols);
          it.posX = Math.round(46 + col * 255 + (rng() - 0.5) * 44);
          it.posY = Math.round(38 + row * 285 + (rng() - 0.5) * 38);
          it.rotation = Math.round((rng() - 0.5) * 14);
          it.scale = Math.round((0.88 + rng() * 0.28) * 20) / 20;
        }
        it.zIndex = idx + 1;
        layouts.push({
          id: it.id,
          pos_x: it.posX,
          pos_y: it.posY,
          scale: it.scale,
          rotation: it.rotation,
          z_index: it.zIndex,
        });
        const el = surface.querySelector('.akg-piece[data-id="' + it.id + '"]');
        if (el) applyTransform(el, it);
      });

      sendCmd("bulk_layout", { layouts });
    }

    surface.addEventListener("pointerdown", function (e) {
      if (e.target === surface) selectItem(null);
    });

    // Trackpad pinch-to-zoom (Chromium/macOS fires wheel with ctrlKey=true)
    wall.addEventListener(
      "wheel",
      function (e) {
        if (isHomeLocked()) return;
        if (e.ctrlKey || e.metaKey) {
          e.preventDefault();
          const factor = Math.exp(-e.deltaY * 0.008);
          setZoom(relZoom * factor, e.clientX, e.clientY);
        }
      },
      { passive: false }
    );

    // Safari/WebKit fallback gesture events (just in case)
    let gestureStartRel = 1.0;
    wall.addEventListener("gesturestart", function (e) {
      if (isHomeLocked()) return;
      e.preventDefault();
      gestureStartRel = relZoom;
    });
    wall.addEventListener("gesturechange", function (e) {
      if (isHomeLocked()) return;
      e.preventDefault();
      setZoom(gestureStartRel * e.scale);
    });

    const zoomOutBtn = document.getElementById("akg-btn-zoom-out");
    const zoomInBtn = document.getElementById("akg-btn-zoom-in");
    if (zoomOutBtn) zoomOutBtn.addEventListener("click", () => setZoom(relZoom - 0.15));
    if (zoomInBtn) zoomInBtn.addEventListener("click", () => setZoom(relZoom + 0.15));
    // Grab-and-drag panning on the read-only home gallery wall
    if (!editable) {
      wall.classList.add("akg-pannable");
      wall.addEventListener("pointerdown", function (e) {
        if (isHomeLocked()) return;
        if (e.target.closest("button, select, .akg-box-resize")) return;
        e.preventDefault();
        wall.classList.add("akg-panning");
        const startX = e.clientX;
        const startY = e.clientY;
        const origSL = wall.scrollLeft;
        const origST = wall.scrollTop;
        let moved = false;

        function onMove(ev) {
          moved = true;
          wall.scrollLeft = Math.max(0, origSL - (ev.clientX - startX));
          wall.scrollTop = Math.max(0, origST - (ev.clientY - startY));
        }
        function onUp() {
          window.removeEventListener("pointermove", onMove);
          window.removeEventListener("pointerup", onUp);
          wall.classList.remove("akg-panning");
          if (moved) scheduleSaveHomeView();
        }
        window.addEventListener("pointermove", onMove);
        window.addEventListener("pointerup", onUp);
      });

      wall.addEventListener("scroll", () => {
        syncBackground();
        scheduleSaveHomeView();
      }, { passive: true });
    } else {
      wall.addEventListener("scroll", syncBackground, { passive: true });
    }

    window.addEventListener("resize", () => {
      if (Math.abs(relZoom - 1.0) < 0.01) {
        fitAllItemsInView();
      } else {
        baseFitZoom = computeFitScale();
        updateSurfaceSize();
        syncBackground();
      }
    });

    const centerBtn = document.getElementById("akg-btn-center");
    if (centerBtn) {
      centerBtn.addEventListener("click", () => {
        fitAllItemsInView();
        if (!editable) scheduleSaveHomeView();
      });
    }

    if (zoomResetBtn) {
      zoomResetBtn.addEventListener("click", () => {
        fitAllItemsInView();
        if (!editable) scheduleSaveHomeView();
      });
    }
    surface.addEventListener("dblclick", (e) => {
      if (e.target === surface) {
        fitAllItemsInView();
        if (!editable) scheduleSaveHomeView();
      }
    });

    const onClick = (id, fn) => {
      const el = document.getElementById(id);
      if (el) el.addEventListener("click", fn);
    };

    onClick("akg-btn-create", () => sendCmd("create"));
    onClick("akg-btn-import", () => sendCmd("import"));
    onClick("akg-btn-popout", () => sendCmd("popout"));

    if (wallSelect && editable) {
      wallSelect.addEventListener("change", () => {
        if (wallSelect.value === "custom" && !customBgUrl) {
          sendCmd("pick_bg");
          return;
        }
        prefs.wall = wallSelect.value;
        applyPrefs();
        sendCmd("prefs", { wall: prefs.wall });
      });
    }
    if (editable) onClick("akg-btn-bg", () => sendCmd("pick_bg"));
    if (btnSpotlight && editable) {
      btnSpotlight.addEventListener("click", () => {
        prefs.spotlight = !prefs.spotlight;
        applyPrefs();
        sendCmd("prefs", { spotlight: prefs.spotlight });
      });
    }
    if (btnSnap && editable) {
      btnSnap.addEventListener("click", () => {
        prefs.snap = !prefs.snap;
        applyPrefs();
        sendCmd("prefs", { snap: prefs.snap });
      });
    }
    if (btnHeight) {
      btnHeight.addEventListener("click", () => {
        isTall = !isTall;
        wall.style.height = isTall ? "680px" : "460px";
        btnHeight.textContent = isTall ? "Compact" : "Tall";
      });
    }

    if (editable) {
      onClick("akg-btn-row", () => arrange("row"));
      onClick("akg-btn-salon", () => arrange("salon"));
      onClick("akg-btn-scatter", () => arrange("scatter"));

      if (frameSelect) {
        frameSelect.addEventListener("change", () => {
          const it = findItem(selectedId);
          if (!it) return;
          it.frameStyle = frameSelect.value;
          const el = surface.querySelector('.akg-piece[data-id="' + it.id + '"]');
          if (el) applyTransform(el, it);
          sendCmd("layout", { id: it.id, frame_style: it.frameStyle });
        });
      }

      const tweakScale = (delta) => {
        const it = findItem(selectedId);
        if (!it) return;
        it.scale = Math.max(
          0.55,
          Math.min(1.9, Math.round(((it.scale || 1) + delta) * 20) / 20)
        );
        const el = surface.querySelector('.akg-piece[data-id="' + it.id + '"]');
        if (el) applyTransform(el, it);
        sendCmd("layout", { id: it.id, scale: it.scale });
      };

      const tweakRot = (val, relative) => {
        const it = findItem(selectedId);
        if (!it) return;
        it.rotation = relative
          ? Math.max(-18, Math.min(18, Math.round((it.rotation || 0) + val)))
          : val;
        const el = surface.querySelector('.akg-piece[data-id="' + it.id + '"]');
        if (el) applyTransform(el, it);
        sendCmd("layout", { id: it.id, rotation: it.rotation });
      };

      onClick("akg-btn-smaller", () => tweakScale(-0.1));
      onClick("akg-btn-larger", () => tweakScale(0.1));
      onClick("akg-btn-rotl", () => tweakRot(-3, true));
      onClick("akg-btn-rotr", () => tweakRot(3, true));
      onClick("akg-btn-rot0", () => tweakRot(0, false));
      onClick("akg-btn-active", () => {
        if (selectedId) sendCmd("set_active", { id: selectedId });
      });
      onClick("akg-btn-save", () => {
        const canvas = canvasMap.get(selectedId);
        if (canvas) sendCmd("save_png", { id: selectedId, dataUrl: canvas.toDataURL("image/png") });
      });
      onClick("akg-btn-reset", () => {
        if (selectedId) sendCmd("reset", { id: selectedId });
      });
      onClick("akg-btn-delete", () => {
        if (selectedId) sendCmd("delete", { id: selectedId });
      });
    }

    const boxDockBtn = document.getElementById("akg-btn-dock");
    const boxFullBtn = document.getElementById("akg-btn-full");
    const boxBar = document.getElementById("akg-bar");
    const boxResize = document.getElementById("akg-box-resize");

    function applyHomePlacement() {
      if (editable) return;
      const mode = prefs.home_mode || "below";
      root.dataset.homeMode = mode;
      if (boxDockBtn) boxDockBtn.style.display = mode === "float" ? "inline-block" : "none";
      if (boxFullBtn) {
        boxFullBtn.classList.toggle("akg-active", mode === "full");
        boxFullBtn.textContent = mode === "full" ? "Exit Full" : "Full";
      }

      if (mode === "full") {
        root.style.width = "100%";
        root.style.maxWidth = "none";
        root.style.left = "";
        root.style.top = "";
        wall.style.height = Math.max(480, prefs.home_h || 560) + "px";
      } else if (mode === "float") {
        const fw = Math.max(280, Math.min(window.innerWidth - 20, prefs.home_w || 520));
        const fh = Math.max(200, Math.min(1200, prefs.home_h || 340));
        root.style.width = fw + "px";
        root.style.maxWidth = "calc(100vw - 16px)";
        const lx = Math.max(8, Math.min(Math.max(8, document.documentElement.scrollWidth - fw - 8), prefs.home_x || 24));
        const ty = Math.max(8, prefs.home_y || 24);
        root.style.left = lx + "px";
        root.style.top = ty + "px";
        wall.style.height = fh + "px";
      } else {
        root.style.width = prefs.home_w ? Math.min(window.innerWidth - 28, prefs.home_w) + "px" : "calc(100% - 28px)";
        root.style.maxWidth = "1200px";
        root.style.left = "";
        root.style.top = "";
        wall.style.height = Math.max(220, prefs.home_h || 440) + "px";
      }
    }

    const minBtn = document.getElementById("akg-btn-min");
    const miniPill = document.getElementById("akg-mini-pill");
    const hideBarBtn = document.getElementById("akg-btn-hide-bar");
    const revealBarBtn = document.getElementById("akg-bar-reveal");
    if (!editable && hideBarBtn) {
      hideBarBtn.addEventListener("click", () => {
        prefs.home_header_hidden = true;
        root.classList.add("akg-header-hidden");
        sendCmd("prefs", { home_header_hidden: true });
      });
    }
    if (!editable && revealBarBtn) {
      revealBarBtn.addEventListener("click", () => {
        prefs.home_header_hidden = false;
        root.classList.remove("akg-header-hidden");
        setTimeout(updateBarLayout, 0);
        sendCmd("prefs", { home_header_hidden: false });
      });
    }
    if (!editable && minBtn) {
      minBtn.addEventListener("click", () => {
        prefs.home_minimized = true;
        root.classList.add("akg-minimized");
        sendCmd("prefs", { home_minimized: true });
        if (typeof global.pycmd === "function") {
          global.pycmd("sealed_art:refresh");
        }
      });
    }
    if (!editable && miniPill) {
      miniPill.addEventListener("click", () => {
        prefs.home_minimized = false;
        root.classList.remove("akg-minimized");
        sendCmd("prefs", { home_minimized: false });
        if (typeof global.pycmd === "function") {
          global.pycmd("sealed_art:refresh");
        }
      });
    }

    if (!editable && lockBtn) {
      lockBtn.addEventListener("click", () => {
        prefs.home_locked = !prefs.home_locked;
        applyLockUI();
        sendCmd("prefs", { home_locked: prefs.home_locked });
      });
    }

    if (!editable && boxDockBtn) {
      boxDockBtn.addEventListener("click", () => {
        prefs.home_mode = "below";
        applyHomePlacement();
        fitAllItemsInView();
        scheduleSaveHomeView();
        sendCmd("prefs", { home_mode: "below" });
      });
    }

    if (!editable && boxFullBtn) {
      boxFullBtn.addEventListener("click", () => {
        prefs.home_mode = prefs.home_mode === "full" ? "below" : "full";
        if (prefs.home_mode === "full") prefs.home_h = Math.max(520, prefs.home_h || 560);
        applyHomePlacement();
        requestAnimationFrame(() => {
          fitAllItemsInView();
          scheduleSaveHomeView();
        });
        sendCmd("prefs", { home_mode: prefs.home_mode, home_h: prefs.home_h });
      });
    }

    // Grab the gallery header bar to freely drag the gallery on the home page (stays anchored to document!)
    if (!editable && boxBar) {
      boxBar.addEventListener("pointerdown", (e) => {
        if (isHomeLocked()) return;
        if (e.target.closest("button, select")) return;
        e.preventDefault();
        const startX = e.pageX;
        const startY = e.pageY;
        const rect = root.getBoundingClientRect();
        const origW = rect.width;
        const origH = wall.getBoundingClientRect().height;
        const origPageX = rect.left + window.scrollX;
        const origPageY = rect.top + window.scrollY;
        let lifted = (prefs.home_mode || "below") === "float";

        function onMove(ev) {
          const dx = ev.pageX - startX;
          const dy = ev.pageY - startY;
          if (!lifted && Math.hypot(dx, dy) > 6) {
            lifted = true;
            prefs.home_mode = "float";
            prefs.home_w = Math.round(origW);
            prefs.home_h = Math.round(origH);
            prefs.home_x = Math.round(origPageX);
            prefs.home_y = Math.round(origPageY);
            applyHomePlacement();
            root.classList.add("akg-box-dragging");
          }
          if (!lifted) return;
          root.classList.add("akg-box-dragging");
          prefs.home_x = Math.max(6, Math.round(origPageX + dx));
          prefs.home_y = Math.max(6, Math.round(origPageY + dy));
          root.style.left = prefs.home_x + "px";
          root.style.top = prefs.home_y + "px";
        }
        function onUp() {
          window.removeEventListener("pointermove", onMove);
          window.removeEventListener("pointerup", onUp);
          root.classList.remove("akg-box-dragging");
          if (lifted) {
            sendCmd("prefs", {
              home_mode: "float",
              home_w: prefs.home_w,
              home_h: prefs.home_h,
              home_x: Math.round(prefs.home_x),
              home_y: Math.round(prefs.home_y),
            });
          }
        }
        window.addEventListener("pointermove", onMove);
        window.addEventListener("pointerup", onUp);
      });
    }

    // Drag bottom-right grip to resize the gallery box itself on the home page
    if (!editable && boxResize) {
      boxResize.addEventListener("pointerdown", (e) => {
        if (isHomeLocked()) return;
        e.preventDefault();
        e.stopPropagation();
        const startX = e.clientX;
        const startY = e.clientY;
        const origW = root.getBoundingClientRect().width;
        const origH = wall.getBoundingClientRect().height;

        function onMove(ev) {
          if ((prefs.home_mode || "below") !== "full") {
            prefs.home_w = Math.max(280, Math.min(window.innerWidth - 16, Math.round(origW + (ev.clientX - startX))));
            root.style.width = prefs.home_w + "px";
          }
          prefs.home_h = Math.max(180, Math.min(1200, Math.round(origH + (ev.clientY - startY))));
          wall.style.height = prefs.home_h + "px";
        }
        function onUp() {
          window.removeEventListener("pointermove", onMove);
          window.removeEventListener("pointerup", onUp);
          sendCmd("prefs", { home_w: prefs.home_w, home_h: prefs.home_h });
        }
        window.addEventListener("pointermove", onMove);
        window.addEventListener("pointerup", onUp);
      });
    }

    applyPrefs();
    applyHomePlacement();
    renderPieces();

    // Restore saved home pan/zoom, or auto-fit so all artworks are visible at 100%
    if (!editable) {
      setTimeout(() => {
        baseFitZoom = computeFitScale();
        const hasSaved =
          prefs.home_scroll_x !== null &&
          prefs.home_scroll_x !== undefined &&
          prefs.home_scroll_y !== null &&
          prefs.home_scroll_y !== undefined;
        if (hasSaved && prefs.home_zoom && Math.abs(prefs.home_zoom - 1.0) >= 0.02) {
          relZoom = Math.max(0.35, Math.min(3.0, prefs.home_zoom));
          zoom = baseFitZoom * relZoom;
          surface.style.transformOrigin = "0 0";
          surface.style.transform = "scale(" + zoom + ")";
          updateSurfaceSize();
          updateZoomLabel();
          wall.scrollLeft = prefs.home_scroll_x;
          wall.scrollTop = prefs.home_scroll_y;
          syncBackground();
        } else {
          fitAllItemsInView();
        }
      }, 40);
    } else {
      fitAllItemsInView();
    }
  }

  global.AnkiSealGallery = { mountGallery };
})(window);
