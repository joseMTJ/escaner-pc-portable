/* Detector local de esquinas de hojas y tarjetas (CI) usando OpenCV.js. */
(function (root, factory) {
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    root.DocumentDetector = factory();
  }
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  const MAX_DETECT_SIDE = 800;
  const MIN_AREA_RATIO = 0.08;
  const CARD_MIN_AREA_RATIO = 0.05;
  const MAX_SIDE_RATIO = 1.75;
  const MAX_ASPECT = 2.60;
  const MAX_TOP_ANGLE = 55.0;
  const MIN_COVERAGE = 0.42;
  const EDGE_THRESHOLD = 32.0;
  const MIN_CONTRAST = 5.0;

  function hypot(dx, dy) {
    return Math.hypot(dx, dy);
  }

  function orderPoints(pts) {
    const sums = pts.map((p) => p[0] + p[1]);
    const diffs = pts.map((p) => p[0] - p[1]);
    const tl = pts[sums.indexOf(Math.min(...sums))];
    const br = pts[sums.indexOf(Math.max(...sums))];
    const tr = pts[diffs.indexOf(Math.max(...diffs))];
    const bl = pts[diffs.indexOf(Math.min(...diffs))];
    return [tl.slice(), tr.slice(), br.slice(), bl.slice()];
  }

  function lineCoeffs(p1, p2) {
    const [x1, y1] = p1;
    const [x2, y2] = p2;
    // Producto cruz (x1, y1, 1) x (x2, y2, 1)
    return [y1 - y2, x2 - x1, x1 * y2 - y1 * x2];
  }

  function intersectLines(la, lb) {
    const x = la[1] * lb[2] - la[2] * lb[1];
    const y = la[2] * lb[0] - la[0] * lb[2];
    const z = la[0] * lb[1] - la[1] * lb[0];
    if (Math.abs(z) < 1e-6) return null;
    return [x / z, y / z];
  }

  function polyArea(pts) {
    let a = 0;
    for (let i = 0; i < pts.length; i++) {
      const [x1, y1] = pts[i];
      const [x2, y2] = pts[(i + 1) % pts.length];
      a += x1 * y2 - x2 * y1;
    }
    return Math.abs(a) * 0.5;
  }

  function isConvexQuad(rect) {
    let sign = 0;
    for (let i = 0; i < 4; i++) {
      const a = rect[i];
      const b = rect[(i + 1) % 4];
      const c = rect[(i + 2) % 4];
      const cross = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]);
      if (Math.abs(cross) < 1e-3) return false;
      const s = cross > 0 ? 1 : -1;
      if (sign === 0) sign = s;
      else if (s !== sign) return false;
    }
    return true;
  }

  function interiorAngles(rect) {
    const out = [];
    for (let i = 0; i < 4; i++) {
      const p = rect[i];
      const a = rect[(i + 3) % 4];
      const b = rect[(i + 1) % 4];
      const v1x = a[0] - p[0], v1y = a[1] - p[1];
      const v2x = b[0] - p[0], v2y = b[1] - p[1];
      const denom = Math.hypot(v1x, v1y) * Math.hypot(v2x, v2y);
      if (denom < 1e-6) return [0];
      const cos = Math.max(-1, Math.min(1, (v1x * v2x + v1y * v2y) / denom));
      out.push((Math.acos(cos) * 180) / Math.PI);
    }
    return out;
  }

  function matPoints(mat) {
    const data = mat.data32S;
    const pts = [];
    for (let i = 0; i < data.length; i += 2) {
      pts.push([data[i], data[i + 1]]);
    }
    return pts;
  }

  function rotatedExtremeQuad(cv, hull) {
    const pts = matPoints(hull);
    const angle = (cv.minAreaRect(hull).angle * Math.PI) / 180;
    const c = Math.cos(angle), s = Math.sin(angle);
    let minSum = Infinity, maxSum = -Infinity, minDiff = Infinity, maxDiff = -Infinity;
    let iTL = 0, iBR = 0, iTR = 0, iBL = 0;
    for (let i = 0; i < pts.length; i++) {
      const rx = pts[i][0] * c + pts[i][1] * s;
      const ry = -pts[i][0] * s + pts[i][1] * c;
      const sum = rx + ry;
      const diff = rx - ry;
      if (sum < minSum) { minSum = sum; iTL = i; }
      if (sum > maxSum) { maxSum = sum; iBR = i; }
      if (diff > maxDiff) { maxDiff = diff; iTR = i; }
      if (diff < minDiff) { minDiff = diff; iBL = i; }
    }
    return [pts[iTL], pts[iTR], pts[iBR], pts[iBL]];
  }

  function reducePolygonToQuad(polyPts, w, h) {
    const pts = polyPts.map((p) => p.slice());
    while (pts.length > 4) {
      const n = pts.length;
      const lens = [];
      for (let i = 0; i < n; i++) {
        const j = (i + 1) % n;
        lens.push([hypot(pts[j][0] - pts[i][0], pts[j][1] - pts[i][1]), i]);
      }
      lens.sort((a, b) => a[0] - b[0]);

      let merged = false;
      for (const [, idx] of lens) {
        const pPrev = pts[(idx - 1 + n) % n];
        const pA = pts[idx];
        const pB = pts[(idx + 1) % n];
        const pNext = pts[(idx + 2) % n];
        const v1x = pA[0] - pPrev[0], v1y = pA[1] - pPrev[1];
        const v2x = pNext[0] - pB[0], v2y = pNext[1] - pB[1];
        const n1 = hypot(v1x, v1y), n2 = hypot(v2x, v2y);
        if (n1 < 1e-3 || n2 < 1e-3) continue;
        const crossSin = Math.abs(v1x * v2y - v1y * v2x) / (n1 * n2);
        if (crossSin > 0.25) {
          const inter = intersectLines(lineCoeffs(pPrev, pA), lineCoeffs(pB, pNext));
          if (inter && inter[0] >= -0.4 * w && inter[0] <= 1.4 * w &&
              inter[1] >= -0.4 * h && inter[1] <= 1.4 * h) {
            const iNext = (idx + 1) % n;
            pts[idx] = inter;
            pts.splice(iNext, 1);
            merged = true;
            break;
          }
        }
      }
      if (!merged) {
        let bestI = 0, bestArea = Infinity;
        for (let i = 0; i < n; i++) {
          const a = pts[(i - 1 + n) % n], b = pts[i], c = pts[(i + 1) % n];
          const area = Math.abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]));
          if (area < bestArea) { bestArea = area; bestI = i; }
        }
        pts.splice(bestI, 1);
      }
    }
    return pts;
  }

  function quadsFromMask(cv, mask, minAreaRatio) {
    const h = mask.rows, w = mask.cols;
    const minArea = h * w * Math.max(0.035, minAreaRatio * 0.7);
    const contours = new cv.MatVector();
    const hier = new cv.Mat();
    const quads = [];
    try {
      cv.findContours(mask, contours, hier, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE);
      const ranked = [];
      for (let i = 0; i < contours.size(); i++) {
        const c = contours.get(i);
        const area = cv.contourArea(c);
        c.delete();
        if (area >= minArea) ranked.push([area, i]);
      }
      ranked.sort((a, b) => b[0] - a[0]);

      for (let k = 0; k < Math.min(3, ranked.length); k++) {
        const [area, idx] = ranked[k];
        const contour = contours.get(idx);
        const hull = new cv.Mat();
        try {
          cv.convexHull(contour, hull, false, true);
          const hullArea = cv.contourArea(hull);
          if (hullArea <= 0 || area / hullArea < 0.72) continue;

          const peri = cv.arcLength(hull, true);
          let found = null;
          for (const eps of [0.015, 0.025, 0.04, 0.06, 0.08]) {
            const approx = new cv.Mat();
            cv.approxPolyDP(hull, approx, eps * peri, true);
            const rows = approx.rows;
            if (rows === 4) {
              found = matPoints(approx);
              approx.delete();
              break;
            }
            approx.delete();
          }
          if (found) {
            quads.push(found);
            continue;
          }
          const tight = new cv.Mat();
          cv.approxPolyDP(hull, tight, 0.01 * peri, true);
          const tPts = matPoints(tight);
          tight.delete();
          if (tPts.length > 4) {
            quads.push(reducePolygonToQuad(tPts, w, h));
          } else if (hull.rows >= 4) {
            quads.push(rotatedExtremeQuad(cv, hull));
          }
        } finally {
          hull.delete();
          contour.delete();
        }
      }
    } finally {
      contours.delete();
      hier.delete();
    }
    return quads;
  }

  function medianFromHist(hist, total) {
    let acc = 0;
    const half = total * 0.5;
    for (let i = 0; i < 256; i++) {
      acc += hist[i];
      if (acc >= half) return i;
    }
    return 128;
  }

  function borderDistanceMask(cv, lab, closeKernel) {
    const h = lab.rows, w = lab.cols;
    const data = lab.data;
    const m = Math.max(4, Math.floor(0.03 * Math.min(h, w)));
    const hL = new Int32Array(256);
    const ha = new Int32Array(256);
    const hb = new Int32Array(256);
    let total = 0;

    for (let y = 0; y < h; y++) {
      const inYBand = y < m || y >= h - m;
      const xStep = inYBand ? 2 : 1;
      for (let x = 0; x < w; x += xStep) {
        if (!inYBand && x >= m && x < w - m) {
          x = w - m - 1;
          continue;
        }
        const off = (y * w + x) * 3;
        hL[data[off]]++;
        ha[data[off + 1]]++;
        hb[data[off + 2]]++;
        total++;
      }
    }

    const bgL = medianFromHist(hL, total);
    const bga = medianFromHist(ha, total);
    const bgb = medianFromHist(hb, total);

    const n = w * h;
    const rawDist = new Float32Array(n);
    let maxDist = 40;
    const histDist = new Int32Array(512);
    for (let i = 0; i < n; i++) {
      const off = i * 3;
      const dL = data[off] - bgL;
      const da = data[off + 1] - bga;
      const db = data[off + 2] - bgb;
      const d = Math.sqrt(dL * dL + 1.5 * (da * da + db * db));
      rawDist[i] = d;
      histDist[Math.min(511, d | 0)]++;
    }
    let acc = 0;
    const target = n * 0.98;
    for (let b = 0; b < 512; b++) {
      acc += histDist[b];
      if (acc >= target) { maxDist = Math.max(40, b); break; }
    }

    const distMat = new cv.Mat(h, w, cv.CV_8UC1);
    const dBytes = distMat.data;
    const scale = 255.0 / maxDist;
    for (let i = 0; i < n; i++) {
      const v = rawDist[i] * scale;
      dBytes[i] = v >= 255 ? 255 : v | 0;
    }

    const blur = new cv.Mat();
    const fg = new cv.Mat();
    const openSe = cv.Mat.ones(5, 5, cv.CV_8U);
    try {
      cv.GaussianBlur(distMat, blur, new cv.Size(5, 5), 0);
      cv.threshold(blur, fg, 0, 255, cv.THRESH_BINARY + cv.THRESH_OTSU);
      cv.morphologyEx(fg, fg, cv.MORPH_CLOSE, closeKernel, new cv.Point(-1, -1), 2);
      cv.morphologyEx(fg, fg, cv.MORPH_OPEN, openSe);
    } finally {
      distMat.delete();
      blur.delete();
      openSe.delete();
    }
    return fg;
  }

  function clusterLines(items, minGap) {
    if (!items.length) return [];
    items.sort((a, b) => a[0] - b[0]);
    const clusters = [[items[0]]];
    for (let i = 1; i < items.length; i++) {
      const cur = clusters[clusters.length - 1];
      if (items[i][0] - cur[cur.length - 1][0] <= minGap) cur.push(items[i]);
      else clusters.push([items[i]]);
    }
    return clusters.map((c) => {
      let best = c[0];
      for (let i = 1; i < c.length; i++) {
        if (c[i][1] > best[1]) best = c[i];
      }
      return best;
    });
  }

  function houghQuads(cv, closedGray) {
    const h = closedGray.rows, w = closedGray.cols;
    const canny = new cv.Mat();
    const edges = new cv.Mat();
    const dil3 = cv.Mat.ones(3, 3, cv.CV_8U);
    const lines = new cv.Mat();
    const quads = [];
    try {
      cv.Canny(closedGray, canny, 30, 95);
      cv.dilate(canny, edges, dil3);
      cv.HoughLinesP(edges, lines, 1, Math.PI / 180, 50, Math.floor(0.18 * Math.min(h, w)), 18);
      if (lines.rows < 4) return quads;

      const sData = lines.data32S;
      const parsed = [];
      const hist = new Float32Array(18);
      for (let i = 0; i < lines.rows; i++) {
        const x1 = sData[i * 4], y1 = sData[i * 4 + 1];
        const x2 = sData[i * 4 + 2], y2 = sData[i * 4 + 3];
        const length = hypot(x2 - x1, y2 - y1);
        if (length < 10) continue;
        let ang = ((Math.atan2(y2 - y1, x2 - x1) * 180) / Math.PI) % 180;
        if (ang < 0) ang += 180;
        const bin = Math.floor((ang % 90) / 5) % 18;
        hist[bin] += length;
        parsed.push([ang, length, [x1, y1], [x2, y2]]);
      }
      if (!parsed.length) return quads;

      let bestBin = 0;
      for (let b = 1; b < 18; b++) if (hist[b] > hist[bestBin]) bestBin = b;
      const theta0 = (bestBin + 0.5) * 5.0;
      const theta1 = (theta0 + 90.0) % 180.0;
      const r0 = (theta0 * Math.PI) / 180;
      const r1 = (theta1 * Math.PI) / 180;
      const nA = [-Math.sin(r0), Math.cos(r0)];
      const nB = [-Math.sin(r1), Math.cos(r1)];
      const cx = w * 0.5, cy = h * 0.5;

      const angDiff = (a, b) => {
        const d = Math.abs(a - b) % 180;
        return Math.min(d, 180 - d);
      };

      const gA = [], gB = [];
      for (const [ang, length, p1, p2] of parsed) {
        const mx = (p1[0] + p2[0]) * 0.5 - cx;
        const my = (p1[1] + p2[1]) * 0.5 - cy;
        if (angDiff(ang, theta0) <= 22.0) gA.push([mx * nA[0] + my * nA[1], length, p1, p2]);
        else if (angDiff(ang, theta1) <= 22.0) gB.push([mx * nB[0] + my * nB[1], length, p1, p2]);
      }

      const minGap = 0.035 * Math.min(h, w);
      const ca = clusterLines(gA, minGap);
      const cb = clusterLines(gB, minGap);
      if (ca.length < 2 || cb.length < 2) return quads;

      const aLow = ca.slice(0, 2), aHigh = ca.slice(-2);
      const bLow = cb.slice(0, 2), bHigh = cb.slice(-2);
      const minSpan = Math.min(h, w) * 0.22;

      for (const t of aLow) {
        for (const b of aHigh) {
          if (b[0] - t[0] < minSpan) continue;
          for (const l of bLow) {
            for (const r of bHigh) {
              if (r[0] - l[0] < minSpan) continue;
              const lt = lineCoeffs(t[2], t[3]);
              const lb = lineCoeffs(b[2], b[3]);
              const ll = lineCoeffs(l[2], l[3]);
              const lr = lineCoeffs(r[2], r[3]);
              const c = [
                intersectLines(lt, ll), intersectLines(lt, lr),
                intersectLines(lb, lr), intersectLines(lb, ll),
              ];
              if (c.every(Boolean)) quads.push(c);
            }
          }
        }
      }
    } finally {
      canny.delete();
      edges.delete();
      dil3.delete();
      lines.delete();
    }
    return quads;
  }

  function borderCoverage(magData, w, h, rect) {
    const samples = 60;
    const band = 3.0;
    let hits = 0, total = 0;
    for (let i = 0; i < 4; i++) {
      const p = rect[i], q = rect[(i + 1) % 4];
      const dx = q[0] - p[0], dy = q[1] - p[1];
      const len = hypot(dx, dy);
      if (len < 10) return 0;
      const nx = -dy / len, ny = dx / len;
      for (let s = 0; s < samples; s++) {
        const t = 0.05 + (0.9 * s) / (samples - 1);
        const bx = p[0] + dx * t, by = p[1] + dy * t;
        let peak = 0;
        for (let k = -2; k <= 2; k++) {
          const off = (k * band) / 2;
          const x = Math.max(0, Math.min(w - 1, Math.round(bx + nx * off)));
          const y = Math.max(0, Math.min(h - 1, Math.round(by + ny * off)));
          const v = magData[y * w + x];
          if (v > peak) peak = v;
        }
        if (peak >= EDGE_THRESHOLD) hits++;
        total++;
      }
    }
    return total ? hits / total : 0;
  }

  function insideOutside(grayData, labData, w, h, rect) {
    const inset = Math.max(4.0, 0.014 * Math.min(w, h));
    let inG = 0, outG = 0, inN = 0, outN = 0;
    let inL = 0, inA = 0, inB = 0, outL = 0, outA = 0, outB = 0;

    for (let i = 0; i < 4; i++) {
      const p = rect[i], q = rect[(i + 1) % 4];
      const dx = q[0] - p[0], dy = q[1] - p[1];
      const len = hypot(dx, dy);
      if (len < 10) return [0, 0];
      const nx = -dy / len, ny = dx / len;
      for (let s = 0; s < 20; s++) {
        const t = 0.15 + (0.7 * s) / 19;
        const bx = p[0] + dx * t, by = p[1] + dy * t;
        const ix = Math.round(bx + nx * inset), iy = Math.round(by + ny * inset);
        if (ix >= 0 && ix < w && iy >= 0 && iy < h) {
          const idx = iy * w + ix;
          inG += grayData[idx];
          inL += labData[idx * 3];
          inA += labData[idx * 3 + 1];
          inB += labData[idx * 3 + 2];
          inN++;
        }
        const ox = Math.round(bx - nx * inset), oy = Math.round(by - ny * inset);
        if (ox >= 0 && ox < w && oy >= 0 && oy < h) {
          const idx = oy * w + ox;
          outG += grayData[idx];
          outL += labData[idx * 3];
          outA += labData[idx * 3 + 1];
          outB += labData[idx * 3 + 2];
          outN++;
        }
      }
    }
    if (!inN || !outN) return [0, 0];
    const deltaL = inG / inN - outG / outN;
    const dL = inL / inN - outL / outN;
    const dA = inA / inN - outA / outN;
    const dB = inB / inN - outB / outN;
    return [deltaL, Math.sqrt(dL * dL + dA * dA + dB * dB)];
  }

  function scoreQuad(grayData, labData, magData, w, h, quad, minAreaRatio) {
    if (!quad || quad.length !== 4) return -1;
    for (const p of quad) {
      if (!p || !Number.isFinite(p[0]) || !Number.isFinite(p[1])) return -1;
    }

    const rect = orderPoints(quad);
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (const [x, y] of rect) {
      if (x < minX) minX = x;
      if (x > maxX) maxX = x;
      if (y < minY) minY = y;
      if (y > maxY) maxY = y;
    }
    if (minX < -0.15 * w || maxX > 1.15 * w || minY < -0.15 * h || maxY > 1.15 * h) return -1;
    if (maxX - minX >= 0.992 * w && maxY - minY >= 0.992 * h) return -1;

    const w0 = hypot(rect[1][0] - rect[0][0], rect[1][1] - rect[0][1]);
    const w1 = hypot(rect[2][0] - rect[3][0], rect[2][1] - rect[3][1]);
    const h0 = hypot(rect[3][0] - rect[0][0], rect[3][1] - rect[0][1]);
    const h1 = hypot(rect[2][0] - rect[1][0], rect[2][1] - rect[1][1]);
    const meanW = (w0 + w1) * 0.5, meanH = (h0 + h1) * 0.5;
    if (meanW < 55 || meanH < 55) return -1;
    if (Math.max(meanW, meanH) / Math.min(meanW, meanH) > MAX_ASPECT) return -1;
    if (Math.max(w0, w1) / Math.max(1, Math.min(w0, w1)) > MAX_SIDE_RATIO) return -1;
    if (Math.max(h0, h1) / Math.max(1, Math.min(h0, h1)) > MAX_SIDE_RATIO) return -1;

    const angles = interiorAngles(rect);
    if (angles.length !== 4 || Math.min(...angles) < 50 || Math.max(...angles) > 130) return -1;

    const areaRatio = polyArea(rect) / (w * h);
    if (areaRatio < minAreaRatio || areaRatio > 0.97) return -1;
    if (!isConvexQuad(rect)) return -1;

    const topAngle = Math.abs((Math.atan2(rect[1][1] - rect[0][1], rect[1][0] - rect[0][0]) * 180) / Math.PI);
    if (topAngle >= MAX_TOP_ANGLE) return -1;

    const coverage = borderCoverage(magData, w, h, rect);
    if (coverage < MIN_COVERAGE) return -1;

    const [deltaL, labSep] = insideOutside(grayData, labData, w, h, rect);
    if (labSep < MIN_CONTRAST && Math.abs(deltaL) < MIN_CONTRAST && coverage < 0.72) return -1;

    const areaScore = Math.min(Math.max((areaRatio - minAreaRatio) / 0.55, 0), 1);
    const contrastVal = Math.max(Math.abs(deltaL), labSep * 0.85);
    let contrastScore = Math.min(Math.max(contrastVal / 45.0, 0), 1);
    if (deltaL > 4.0) contrastScore = Math.min(1.0, contrastScore + 0.08);

    const angleErr = angles.reduce((acc, a) => acc + Math.abs(a - 90), 0) / 160.0;
    const rectScore = Math.max(0, 1 - angleErr);

    let edgeHits = 0;
    for (let i = 0; i < 4; i++) {
      const mx = (rect[i][0] + rect[(i + 1) % 4][0]) * 0.5;
      const my = (rect[i][1] + rect[(i + 1) % 4][1]) * 0.5;
      if (mx <= 3 || mx >= w - 4 || my <= 3 || my >= h - 4) edgeHits++;
    }
    return 0.45 * coverage + 0.30 * contrastScore + 0.18 * areaScore + 0.07 * rectScore - 0.04 * edgeHits;
  }

  function refineQuad(magData, w, h, quad, maxShift = 5) {
    const rect = orderPoints(quad);
    const lines = [];
    for (let i = 0; i < 4; i++) {
      const p = rect[i], q = rect[(i + 1) % 4];
      const dx = q[0] - p[0], dy = q[1] - p[1];
      const len = hypot(dx, dy);
      if (len < 20) return rect;
      const nx = -dy / len, ny = dx / len;
      let bestOff = 0, bestVal = -1;
      for (let off = -maxShift; off <= maxShift; off++) {
        let sum = 0;
        for (let s = 0; s < 25; s++) {
          const t = 0.15 + (0.7 * s) / 24;
          const x = Math.max(0, Math.min(w - 1, Math.round(p[0] + dx * t + nx * off)));
          const y = Math.max(0, Math.min(h - 1, Math.round(p[1] + dy * t + ny * off)));
          sum += magData[y * w + x];
        }
        const val = sum / 25;
        if (val > bestVal || (Math.abs(val - bestVal) < 1e-3 && Math.abs(off) < Math.abs(bestOff))) {
          bestVal = val;
          bestOff = off;
        }
      }
      const shift = bestVal >= EDGE_THRESHOLD * 0.85 ? bestOff : 0;
      lines.push(lineCoeffs([p[0] + nx * shift, p[1] + ny * shift], [q[0] + nx * shift, q[1] + ny * shift]));
    }
    const corners = [
      intersectLines(lines[3], lines[0]),
      intersectLines(lines[0], lines[1]),
      intersectLines(lines[1], lines[2]),
      intersectLines(lines[2], lines[3]),
    ];
    if (corners.some((c) => !c)) return rect;
    return orderPoints(corners);
  }

  /**
   * Detecta el cuadrilátero de una hoja o tarjeta (CI) en ``mat`` (RGBA).
   * Devuelve 4 puntos normalizados [x, y] en [0, 1], o null si no detecta nada fiable.
   */
  function detectQuadFromMat(cv, rgbaMat, opts = {}) {
    const isCard = Boolean(opts.isCard);
    const minAreaRatio = isCard ? CARD_MIN_AREA_RATIO : MIN_AREA_RATIO;
    const h = rgbaMat.rows, w = rgbaMat.cols;
    if (w < 60 || h < 60) return null;

    const toDelete = [];
    const track = (m) => { toDelete.push(m); return m; };

    try {
      const rgb = track(new cv.Mat());
      cv.cvtColor(rgbaMat, rgb, cv.COLOR_RGBA2RGB);
      const lab = track(new cv.Mat());
      cv.cvtColor(rgb, lab, cv.COLOR_RGB2Lab);
      const hsv = track(new cv.Mat());
      cv.cvtColor(rgb, hsv, cv.COLOR_RGB2HSV);
      const gray = track(new cv.Mat());
      cv.cvtColor(rgbaMat, gray, cv.COLOR_RGBA2GRAY);
      const smooth = track(new cv.Mat());
      cv.GaussianBlur(gray, smooth, new cv.Size(5, 5), 0);

      const gx = track(new cv.Mat()), gy = track(new cv.Mat()), mag = track(new cv.Mat());
      cv.Sobel(smooth, gx, cv.CV_32F, 1, 0, 3);
      cv.Sobel(smooth, gy, cv.CV_32F, 0, 1, 3);
      cv.magnitude(gx, gy, mag);
      const magData = new Float32Array(mag.data32F);
      for (let y = 0; y < h; y++) {
        for (let x = 0; x < w; x++) {
          if (y < 3 || y >= h - 3 || x < 3 || x >= w - 3) magData[y * w + x] = 0;
        }
      }

      const labCh = track(new cv.MatVector());
      cv.split(lab, labCh);
      const L = track(labCh.get(0));
      const lightness = track(new cv.Mat());
      cv.GaussianBlur(L, lightness, new cv.Size(5, 5), 0);

      const bright = track(new cv.Mat());
      cv.threshold(lightness, bright, 0, 255, cv.THRESH_BINARY + cv.THRESH_OTSU);
      const m = Math.max(4, Math.floor(0.04 * Math.min(h, w)));
      const bData = bright.data;
      let borderSum = 0, borderN = 0, centerSum = 0, centerN = 0;
      const y0 = Math.floor(h / 4), y1 = Math.floor((3 * h) / 4);
      const x0 = Math.floor(w / 4), x1 = Math.floor((3 * w) / 4);
      for (let y = 0; y < h; y += 2) {
        for (let x = 0; x < w; x += 2) {
          const val = bData[y * w + x];
          if (y < m || y >= h - m || x < m || x >= w - m) { borderSum += val; borderN++; }
          else if (y >= y0 && y < y1 && x >= x0 && x < x1) { centerSum += val; centerN++; }
        }
      }
      if (borderN && centerN && borderSum / borderN > centerSum / centerN) {
        cv.bitwise_not(bright, bright);
      }

      let kSize = Math.max(11, Math.floor(Math.min(h, w) / 28));
      if (kSize % 2 === 0) kSize++;
      const kernel = track(cv.getStructuringElement(cv.MORPH_RECT, new cv.Size(kSize, kSize)));
      const open3 = track(cv.Mat.ones(3, 3, cv.CV_8U));
      const anchor = new cv.Point(-1, -1);

      const filled = track(new cv.Mat());
      cv.morphologyEx(bright, filled, cv.MORPH_CLOSE, kernel, anchor, 2);
      cv.morphologyEx(filled, filled, cv.MORPH_OPEN, open3);

      const hsvCh = track(new cv.MatVector());
      cv.split(hsv, hsvCh);
      const S = track(hsvCh.get(1));
      const neutral = track(new cv.Mat(h, w, cv.CV_8UC1));
      const sData = S.data, nData = neutral.data;
      for (let i = 0; i < nData.length; i++) nData[i] = sData[i] < 100 ? 255 : 0;
      cv.morphologyEx(neutral, neutral, cv.MORPH_CLOSE, kernel, anchor, 2);
      const paper = track(new cv.Mat());
      cv.bitwise_and(filled, neutral, paper);

      const borderFg = track(borderDistanceMask(cv, lab, kernel));

      let eraseK = Math.max(9, Math.floor(Math.min(h, w) / 42));
      if (eraseK % 2 === 0) eraseK++;
      const eraseSe = track(cv.getStructuringElement(cv.MORPH_ELLIPSE, new cv.Size(eraseK, eraseK)));
      const closedGray = track(new cv.Mat());
      const openedGray = track(new cv.Mat());
      cv.morphologyEx(smooth, closedGray, cv.MORPH_CLOSE, eraseSe);
      cv.morphologyEx(smooth, openedGray, cv.MORPH_OPEN, eraseSe);

      const close5 = track(cv.Mat.ones(5, 5, cv.CV_8U));
      const masks = [paper, filled, borderFg];
      for (const [src, lo, hi] of [
        [closedGray, 35, 110],
        [closedGray, 60, 170],
        [openedGray, 40, 130],
        [smooth, 30, 100],
      ]) {
        const cImg = track(new cv.Mat());
        cv.Canny(src, cImg, lo, hi);
        cv.dilate(cImg, cImg, open3);
        cv.morphologyEx(cImg, cImg, cv.MORPH_CLOSE, close5);
        masks.push(cImg);
      }

      const candidates = [];
      for (const mask of masks) {
        for (const q of quadsFromMask(cv, mask, minAreaRatio)) candidates.push(q);
      }
      for (const q of houghQuads(cv, closedGray)) candidates.push(q);

      const grayData = gray.data;
      const labData = lab.data;
      let best = null, bestScore = -1;
      for (const q of candidates) {
        const sc = scoreQuad(grayData, labData, magData, w, h, q, minAreaRatio);
        if (sc > bestScore) { best = q; bestScore = sc; }
      }
      if (!best) return null;

      const refined = refineQuad(magData, w, h, best);
      if (scoreQuad(grayData, labData, magData, w, h, refined, minAreaRatio) >= bestScore) {
        best = refined;
      }
      best = orderPoints(best);
      return best.map(([x, y]) => [
        Math.max(0, Math.min(1, x / w)),
        Math.max(0, Math.min(1, y / h)),
      ]);
    } finally {
      for (const m of toDelete) {
        try { m.delete(); } catch (_) {}
      }
    }
  }

  function detectFromImage(cv, img, opts = {}) {
    const nw = img.naturalWidth || img.width;
    const nh = img.naturalHeight || img.height;
    if (!nw || !nh) return null;
    const scale = Math.min(1, MAX_DETECT_SIDE / Math.max(nw, nh));
    const w = Math.max(1, Math.round(nw * scale));
    const h = Math.max(1, Math.round(nh * scale));

    const scratch = document.createElement("canvas");
    scratch.width = w;
    scratch.height = h;
    scratch.getContext("2d").drawImage(img, 0, 0, w, h);
    const mat = cv.imread(scratch);
    try {
      return detectQuadFromMat(cv, mat, opts);
    } finally {
      mat.delete();
    }
  }

  function isReasonableNormalizedQuad(normQuad, isCard = false) {
    if (!Array.isArray(normQuad) || normQuad.length !== 4) return false;
    for (const p of normQuad) {
      if (!p || !Number.isFinite(p[0]) || !Number.isFinite(p[1])) return false;
      if (p[0] < -0.05 || p[0] > 1.05 || p[1] < -0.05 || p[1] > 1.05) return false;
    }
    const rect = orderPoints(normQuad);
    if (!isConvexQuad(rect)) return false;
    const angles = interiorAngles(rect);
    if (angles.length !== 4 || Math.min(...angles) < 40 || Math.max(...angles) > 140) return false;
    const area = polyArea(rect);
    const minArea = isCard ? 0.04 : 0.06;
    if (area < minArea || area > 0.98) return false;
    const w0 = hypot(rect[1][0] - rect[0][0], rect[1][1] - rect[0][1]);
    const w1 = hypot(rect[2][0] - rect[3][0], rect[2][1] - rect[3][1]);
    const h0 = hypot(rect[3][0] - rect[0][0], rect[3][1] - rect[0][1]);
    const h1 = hypot(rect[2][0] - rect[1][0], rect[2][1] - rect[1][1]);
    const mw = (w0 + w1) * 0.5, mh = (h0 + h1) * 0.5;
    if (mw < 0.08 || mh < 0.08) return false;
    if (Math.max(mw, mh) / Math.min(mw, mh) > 2.8) return false;
    return true;
  }

  /**
   * Valida esquinas normalizadas (ej. salida de IA) y, si ``cv`` está listo,
   * ajusta ligeramente cada lado (±6 px) al gradiente más cercano del papel.
   */
  function refineFromNormalizedQuad(cv, img, normQuad, opts = {}) {
    const isCard = Boolean(opts.isCard);
    if (!isReasonableNormalizedQuad(normQuad, isCard)) return null;
    const ordered = orderPoints(normQuad).map(([x, y]) => [
      Math.max(0, Math.min(1, x)),
      Math.max(0, Math.min(1, y)),
    ]);
    if (!cv || !cv.Mat || !img) return ordered;

    const nw = img.naturalWidth || img.width;
    const nh = img.naturalHeight || img.height;
    if (!nw || !nh) return ordered;
    const scale = Math.min(1, MAX_DETECT_SIDE / Math.max(nw, nh));
    const w = Math.max(1, Math.round(nw * scale));
    const h = Math.max(1, Math.round(nh * scale));

    const scratch = document.createElement("canvas");
    scratch.width = w;
    scratch.height = h;
    scratch.getContext("2d").drawImage(img, 0, 0, w, h);
    const mat = cv.imread(scratch);
    const toDelete = [mat];
    const track = (m) => { toDelete.push(m); return m; };
    try {
      const gray = track(new cv.Mat());
      cv.cvtColor(mat, gray, cv.COLOR_RGBA2GRAY);
      const smooth = track(new cv.Mat());
      cv.GaussianBlur(gray, smooth, new cv.Size(5, 5), 0);
      const gx = track(new cv.Mat()), gy = track(new cv.Mat()), mag = track(new cv.Mat());
      cv.Sobel(smooth, gx, cv.CV_32F, 1, 0, 3);
      cv.Sobel(smooth, gy, cv.CV_32F, 0, 1, 3);
      cv.magnitude(gx, gy, mag);
      const magData = mag.data32F;

      const pxQuad = ordered.map(([x, y]) => [x * w, y * h]);
      const baseCov = borderCoverage(magData, w, h, pxQuad);
      const refined = refineQuad(magData, w, h, pxQuad, 6);
      const normRefined = refined.map(([x, y]) => [
        Math.max(0, Math.min(1, x / w)),
        Math.max(0, Math.min(1, y / h)),
      ]);
      if (isReasonableNormalizedQuad(normRefined, isCard) &&
          borderCoverage(magData, w, h, refined) >= baseCov) {
        return normRefined;
      }
      return ordered;
    } catch (_) {
      return ordered;
    } finally {
      for (const m of toDelete) {
        try { m.delete(); } catch (_) {}
      }
    }
  }

  return { detectFromImage, detectQuadFromMat, refineFromNormalizedQuad, orderPoints };
});
