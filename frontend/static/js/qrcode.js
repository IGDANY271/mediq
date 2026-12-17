/* Offline ISO/IEC 18004 QR Code SVG Generator (Versions 1-9, EC Level L, Byte Mode) */
const MediQQR = (() => {
  const EXP = new Uint8Array(512);
  const LOG = new Uint8Array(256);
  for (let i = 0, x = 1; i < 255; i++) {
    EXP[i] = x;
    LOG[x] = i;
    x <<= 1;
    if (x & 0x100) x ^= 0x11d;
  }
  for (let i = 255; i < 512; i++) EXP[i] = EXP[i - 255];

  function gfMul(a, b) {
    return a === 0 || b === 0 ? 0 : EXP[LOG[a] + LOG[b]];
  }

  function rsRemainder(data, ecCount) {
    let gen = [1];
    for (let i = 0; i < ecCount; i++) {
      const next = new Array(gen.length + 1).fill(0);
      for (let j = 0; j < gen.length; j++) {
        next[j] ^= gen[j];
        next[j + 1] ^= gfMul(gen[j], EXP[i]);
      }
      gen = next;
    }
    const rem = new Array(ecCount).fill(0);
    for (let i = 0; i < data.length; i++) {
      const factor = data[i] ^ rem.shift();
      rem.push(0);
      if (factor !== 0) {
        for (let j = 0; j < ecCount; j++) {
          rem[j] ^= gfMul(gen[j + 1], factor);
        }
      }
    }
    return rem;
  }

  // [version, size, totalDataCW, ecPerBlock, numBlocks, maxBytes, alignCoords, verInfo]
  const VERSIONS = [
    [1, 21, 19, 7, 1, 17, [], 0],
    [2, 25, 34, 10, 1, 32, [6, 18], 0],
    [3, 29, 55, 15, 1, 53, [6, 22], 0],
    [4, 33, 80, 20, 1, 78, [6, 26], 0],
    [5, 37, 108, 26, 1, 106, [6, 30], 0],
    [6, 41, 136, 18, 2, 134, [6, 34], 0],
    [7, 45, 156, 20, 2, 154, [6, 22, 38], 0x07c94],
    [8, 49, 194, 24, 2, 192, [6, 24, 42], 0x085bc],
    [9, 53, 232, 30, 2, 230, [6, 26, 46], 0x09a99],
  ];

  function encodeMatrix(text) {
    const bytes = new TextEncoder().encode(String(text));
    const spec = VERSIONS.find((v) => bytes.length <= v[5]);
    if (!spec) {
      throw new Error(`QR payload is ${bytes.length} bytes (max 230 supported).`);
    }
    const [version, size, totalDataCW, ecPerBlock, numBlocks, , alignCoords, verInfo] = spec;

    const bits = [];
    const pushBits = (val, len) => {
      for (let i = len - 1; i >= 0; i--) bits.push((val >>> i) & 1);
    };

    pushBits(0b0100, 4); // Byte mode
    pushBits(bytes.length, 8); // 8-bit char count (Versions 1-9)
    bytes.forEach((b) => pushBits(b, 8));

    const maxBits = totalDataCW * 8;
    for (let i = 0; i < 4 && bits.length < maxBits; i++) bits.push(0);
    while (bits.length % 8 !== 0) bits.push(0);

    const data = [];
    for (let i = 0; i < bits.length; i += 8) {
      let byte = 0;
      for (let b = 0; b < 8; b++) byte = (byte << 1) | bits[i + b];
      data.push(byte);
    }
    for (let padIdx = 0; data.length < totalDataCW; padIdx++) {
      data.push(padIdx % 2 === 0 ? 0xec : 0x11);
    }

    // Split into equal blocks (Versions 1-9 Level L) and interleave data + EC codewords
    const blockDataLen = totalDataCW / numBlocks;
    const dataBlocks = [];
    const ecBlocks = [];
    for (let b = 0; b < numBlocks; b++) {
      const slice = data.slice(b * blockDataLen, (b + 1) * blockDataLen);
      dataBlocks.push(slice);
      ecBlocks.push(rsRemainder(slice, ecPerBlock));
    }

    const codewords = [];
    for (let i = 0; i < blockDataLen; i++) {
      for (let b = 0; b < numBlocks; b++) codewords.push(dataBlocks[b][i]);
    }
    for (let i = 0; i < ecPerBlock; i++) {
      for (let b = 0; b < numBlocks; b++) codewords.push(ecBlocks[b][i]);
    }

    const allBits = [];
    codewords.forEach((cw) => {
      for (let i = 7; i >= 0; i--) allBits.push((cw >>> i) & 1);
    });

    const grid = Array.from({ length: size }, () => new Uint8Array(size));
    const isFunc = Array.from({ length: size }, () => new Uint8Array(size));

    const setFunc = (r, c, val) => {
      if (r >= 0 && r < size && c >= 0 && c < size) {
        grid[r][c] = val ? 1 : 0;
        isFunc[r][c] = 1;
      }
    };

    const drawFinder = (top, left) => {
      for (let dr = -1; dr <= 7; dr++) {
        for (let dc = -1; dc <= 7; dc++) {
          const inBox = dr >= 0 && dr <= 6 && dc >= 0 && dc <= 6;
          const border = dr === 0 || dr === 6 || dc === 0 || dc === 6;
          const inner = dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4;
          setFunc(top + dr, left + dc, inBox && (border || inner));
        }
      }
    };

    drawFinder(0, 0);
    drawFinder(0, size - 7);
    drawFinder(size - 7, 0);

    // Alignment patterns (skip coordinates overlapping the 3 finder patterns)
    for (const ar of alignCoords) {
      for (const ac of alignCoords) {
        if (
          (ar === 6 && ac === 6) ||
          (ar === 6 && ac === size - 7) ||
          (ar === size - 7 && ac === 6)
        ) {
          continue;
        }
        for (let dr = -2; dr <= 2; dr++) {
          for (let dc = -2; dc <= 2; dc++) {
            setFunc(ar + dr, ac + dc, Math.max(Math.abs(dr), Math.abs(dc)) !== 1);
          }
        }
      }
    }

    // Timing patterns
    for (let i = 8; i < size - 8; i++) {
      setFunc(6, i, i % 2 === 0);
      setFunc(i, 6, i % 2 === 0);
    }

    // Reserve format info + dark module
    for (let i = 0; i <= 8; i++) {
      if (!isFunc[8][i]) setFunc(8, i, 0);
      if (!isFunc[i][8]) setFunc(i, 8, 0);
    }
    for (let i = 0; i < 8; i++) {
      setFunc(8, size - 1 - i, 0);
      setFunc(size - 1 - i, 8, 0);
    }
    setFunc(size - 8, 8, 1);

    // Version info blocks (Versions 7-9)
    if (version >= 7 && verInfo) {
      for (let i = 0; i < 18; i++) {
        const bit = (verInfo >>> i) & 1;
        const a = size - 11 + (i % 3);
        const b = Math.floor(i / 3);
        setFunc(a, b, bit);
        setFunc(b, a, bit);
      }
    }

    // Place data bits (zigzag) + Mask 0: (r + c) % 2 === 0
    let bitIdx = 0;
    let upward = true;
    for (let col = size - 1; col > 0; col -= 2) {
      if (col === 6) col--;
      for (let step = 0; step < size; step++) {
        const r = upward ? size - 1 - step : step;
        for (let dx = 0; dx < 2; dx++) {
          const c = col - dx;
          if (!isFunc[r][c]) {
            const bit = bitIdx < allBits.length ? allBits[bitIdx++] : 0;
            grid[r][c] = bit ^ ((r + c) % 2 === 0 ? 1 : 0);
          }
        }
      }
      upward = !upward;
    }

    // Format string for EC Level L (01) + Mask 0 (000) = 0x77C4
    const fmt = 0x77c4;
    const fmtBit = (i) => (fmt >>> i) & 1;
    const tlCoords = [
      [8, 0], [8, 1], [8, 2], [8, 3], [8, 4], [8, 5], [8, 7], [8, 8],
      [7, 8], [5, 8], [4, 8], [3, 8], [2, 8], [1, 8], [0, 8],
    ];
    for (let i = 0; i < 15; i++) {
      const b = fmtBit(14 - i);
      grid[tlCoords[i][0]][tlCoords[i][1]] = b;
      if (i < 7) {
        grid[size - 1 - i][8] = b;
      } else {
        grid[8][size - 15 + i] = b;
      }
    }

    return grid;
  }

  function toSVG(text, sizePx = 156) {
    const grid = encodeMatrix(text);
    const n = grid.length;
    const quiet = 4; // ISO/IEC 18004 minimum quiet zone
    const total = n + quiet * 2;
    let rects = "";
    for (let r = 0; r < n; r++) {
      for (let c = 0; c < n; c++) {
        if (grid[r][c]) {
          rects += `<rect x="${c + quiet}" y="${r + quiet}" width="1" height="1"/>`;
        }
      }
    }
    return `<svg xmlns="http://www.w3.org/2000/svg" width="${sizePx}" height="${sizePx}" viewBox="0 0 ${total} ${total}" shape-rendering="crispEdges" role="img" aria-label="Token QR Code"><rect width="100%" height="100%" fill="#ffffff"/><g fill="#0f172a">${rects}</g></svg>`;
  }

  function trackURL(tokenUuid) {
    return `${window.location.origin}/book?track=${encodeURIComponent(String(tokenUuid || "").trim())}`;
  }

  function parseCheckinPayload(raw) {
    const text = String(raw || "").trim();
    try {
      if (/^https?:\/\//i.test(text)) {
        const u = new URL(text);
        const track = u.searchParams.get("track");
        if (track) return { token_uuid: track.trim() };
      }
    } catch {}
    const uuidMatch = text.match(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i);
    if (uuidMatch) return { token_uuid: uuidMatch[0] };
    if (/^[A-Za-z]\d+-\d+$/i.test(text)) return { token_number: text.toUpperCase() };
    return { phone: text };
  }

  return { toSVG, trackURL, parseCheckinPayload };
})();