// Very weak chroma can collapse all three sampled channels onto Y. A single
// threshold is then wrong when green and magenta swap brightness. Learn the
// actual ordering on this exposure, including differences in YUV matrices.
// A table entry is a tentative symbol only. RS and both CRCs remain required.
unsafe fn from_luma(mask: u32) -> u32 {
    let pilot_at = |col: usize, bit: usize| (col * ROWS + ROWS - 1) * 8 + bit;
    let start = PART + 10 - (ROWS - 1) * K;
    let mut centers = [0i32; 8];
    let mut count = [0i32; 8];
    let mut chroma = 0;
    for col in start..K {
        for bit in 0..8 {
            let i = pilot_at(col, bit);
            let v = SAMPLES[MAP[i] as usize];
            chroma += (v[0] - v[1]).abs() as i32 + (v[2] - v[1]).abs() as i32;
            let n = MASK[i] as usize;
            centers[n] += yuv(v);
            count[n] += 1;
        }
    }
    if chroma > 344 * 22 {
        return mask;
    }
    for n in 0..8 {
        if count[n] < 8 {
            return mask;
        }
        centers[n] = (centers[n] + count[n] / 2) / count[n];
    }
    if centers[7] - centers[0] < 60 {
        return mask;
    }
    let mut err = 0;
    for col in start..K {
        for bit in 0..8 {
            let i = pilot_at(col, bit);
            err += (yuv(SAMPLES[MAP[i] as usize]) - centers[MASK[i] as usize]).abs();
        }
    }
    // Heavy glare and severe blur are poor fits. Don't spend a full pass.
    if err > 344 * 12 {
        return mask;
    }
    let mut lut = [0u8; 256];
    for y in 0..256 {
        let mut best = 256;
        for (label, &mean) in centers.iter().enumerate() {
            let d = (y as i32 - mean).abs();
            if d < best {
                best = d;
                lut[y] = label as u8
            }
        }
    }
    for byte in 0..LANES {
        let index = (byte % ROWS) * 255 + byte / ROWS;
        let mut out = [0u8; 3];
        for bit in 0..8 {
            let i = byte * 8 + bit;
            // A projected coordinate just outside the image can extrapolate
            // beyond the sensor range. Bound only the table lookup. All
            // recovered bytes still need the normal parity and CRC checks.
            let light = yuv(SAMPLES[MAP[i] as usize]).clamp(0, 255);
            let color = lut[light as usize] ^ MASK[i];
            for p in 0..3 {
                out[p] |= (((color & PLANE[p]) != 0) as u8) << bit
            }
        }
        for p in 0..3 {
            if mask & (1 << p) == 0 {
                WORK[p][index] = out[p]
            }
        }
    }
    unpack(mask)
}
