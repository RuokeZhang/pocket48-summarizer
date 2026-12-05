(() => {
  "use strict";

  const W = 720;
  const PAD = 32;
  const CW = W - PAD * 2;
  const SCALE = 2;
  // iPhone and iPad browsers draw nothing on a canvas over 4096×4096 pixels in area, and
  // Firefox refuses sides over 32767, so long posters are rendered at a lower scale.
  const MAX_CANVAS_AREA = 4096 * 4096;
  const MAX_CANVAS_SIDE = 32767;
  const FONT = "FusionPixel";
  const C = {
    navy: "#262840", navyPanel: "#33365A", navyLine: "#4A4D78",
    cream: "#FFF4DE", creamPanel: "#F6E7C8", creamLine: "#E2CFA8",
    ink: "#262840", inkMuted: "#5E5872", light: "#FFF4DE", lightMuted: "#BDB8D6",
    pink: "#F49AB0", accent: "#C2456E", room: "#3A7FC2", danmaku: "#C2456E",
    missed: "#E2CFA8", yearOld: "#B0657F", yearNew: "#F49AB0"
  };
  const HEAT = [[0, C.creamPanel], [1, "#F3C1CC"], [5, "#E58AA3"], [15, "#C2456E"], [40, "#7A1F45"]];

  // ---------- drawing primitives ----------
  const font = (size) => `${size}px "${FONT}"`;
  const measure = (p, text, size) => { p.ctx.font = font(size); return p.ctx.measureText(text).width; };
  // Snap to whole pixels so adjacent pixel-art rows never leave anti-aliased seams.
  const rect = (p, x, y, w, h, color) => {
    if (!p.draw || w <= 0 || h <= 0) return;
    const left = Math.round(x), top = Math.round(y);
    p.ctx.fillStyle = color;
    p.ctx.fillRect(left, top, Math.round(x + w) - left, Math.round(y + h) - top);
  };
  const text = (p, value, x, y, size, color, align = "left") => {
    if (!p.draw) return;
    p.ctx.font = font(size);
    p.ctx.fillStyle = color;
    p.ctx.textAlign = align;
    p.ctx.textBaseline = "top";
    p.ctx.fillText(value, x, y);
  };
  const wrap = (p, value, maxWidth, size) => {
    const lines = [];
    let line = "";
    for (const char of Array.from(String(value))) {
      if (char === "\n") { lines.push(line); line = ""; continue; }
      const hangs = p.hangPunctuation && "，。、；：！？）”".includes(char);
      if (line && !hangs && measure(p, line + char, size) > maxWidth) { lines.push(line); line = char; } else { line += char; }
    }
    if (line) lines.push(line);
    return lines.length ? lines : [""];
  };
  const para = (p, value, x, y, maxWidth, size, color, lineHeight = size * 1.5) => {
    const lines = wrap(p, value, maxWidth, size);
    lines.forEach((line, index) => text(p, line, x, y + index * lineHeight, size, color));
    return y + lines.length * lineHeight;
  };
  const frame = (p, x, y, w, h, fill, border) => {
    rect(p, x, y, w, h, fill);
    rect(p, x, y - 4, w, 4, border);
    rect(p, x, y + h, w, 4, border);
    rect(p, x - 4, y, 4, h, border);
    rect(p, x + w, y, 4, h, border);
  };
  const background = (p, y, h, color) => rect(p, 0, y, W, h, color);
  const divider = (p, y, top, bottom) => {
    background(p, y, 24, top);
    for (let column = 0; column < W / 8; column += 1) {
      const step = [8, 16, 8, 0][column % 4] + 8;
      rect(p, column * 8, y + 24 - step, 8, step, bottom);
    }
    return y + 24;
  };
  const fmt = (value) => Number(value).toLocaleString("zh-CN");
  const chinaDate = (iso) => (iso || "").slice(0, 10).replaceAll("-", ".");
  const scopeLabel = (scope) => (scope === "2026" ? "2026" : "2025—2026");

  // ---------- pixel scene ----------
  const seeded = (seed) => () => { seed = (seed * 9301 + 49297) % 233280; return seed / 233280; };
  const BUBBLE = [".ooooooo.", "owwwwwwwo", "owswswswo", "owwwwwwwo", ".ooooooo.", "..oo.....", "..o......"];
  const HEART = [".rr.rr.", "rrrrrrr", "rrrrrrr", ".rrrrr.", "..rrr..", "...r..."];

  const scene = (p, y) => {
    const gw = 180, gh = 66, unit = 4;
    if (p.draw) {
      const grid = Array.from({ length: gh }, () => new Array(gw).fill(null));
      const fill = (x0, y0, x1, y1, color) => {
        for (let yy = Math.max(0, y0); yy < Math.min(gh, y1); yy += 1)
          for (let xx = Math.max(0, x0); xx < Math.min(gw, x1); xx += 1) grid[yy][xx] = color;
      };
      const stamp = (rows, colors, x0, y0) => rows.forEach((row, ry) => Array.from(row).forEach((char, rx) => {
        if (char !== "." && y0 + ry < gh && x0 + rx < gw) grid[y0 + ry][x0 + rx] = colors[char];
      }));
      [[0, 14, "#1E1F36"], [14, 26, "#262840"], [26, 36, "#34315E"], [36, 44, "#4E3F78"], [44, 50, "#7B5389"], [50, 66, "#B66C8A"]]
        .forEach(([top, bottom, color]) => fill(0, top, gw, bottom, color));
      const random = seeded(48);
      for (let index = 0; index < 44; index += 1) {
        const sx = Math.floor(random() * gw), sy = Math.floor(random() * 34);
        grid[sy][sx] = random() < 0.6 ? "#FFF4DE" : "#BDB8D6";
      }
      for (let yy = 5; yy <= 17; yy += 1)
        for (let xx = 98; xx <= 110; xx += 1)
          if ((xx - 104) ** 2 + (yy - 11) ** 2 <= 38) grid[yy][xx] = "#FFE9B8";
      for (let xx = 0; xx < gw; xx += 1) fill(xx, Math.floor(40 - 6 * Math.sin(xx / 13 + 3) - 4 * Math.sin(xx / 5.3)), xx + 1, gh, "#3E3668");
      for (let xx = 0; xx < gw; xx += 1) fill(xx, Math.floor(47 - 4 * Math.sin(xx / 9 + 1) - 2 * Math.sin(xx / 3.7)), xx + 1, gh, "#4C3F70");
      fill(0, 56, gw, gh, "#253A5C");
      const waves = seeded(9);
      for (let yy = 57; yy < gh; yy += 2)
        for (let index = 0; index < 7; index += 1) { const wx = Math.floor(waves() * (gw - 6)); fill(wx, yy, wx + 2 + Math.floor(waves() * 4), yy + 1, "#3D628A"); }
      for (let xx = 0; xx < 78; xx += 1) {
        const top = Math.max(30, Math.min(Math.floor(30 + 0.012 * (xx - 24) ** 2), 56));
        fill(xx, top, xx + 1, gh, "#2E5650");
        fill(xx, top, xx + 1, top + 1, "#5E9B7A");
      }
      [[4, 36], [50, 40], [62, 46], [18, 26]].forEach(([tx, ty]) => {
        fill(tx + 2, ty + 4, tx + 3, ty + 8, "#5A3A2A");
        [[1, 4], [0, 5], [0, 5], [1, 4]].forEach(([left, right], offset) => fill(tx + left, ty + offset, tx + right, ty + offset + 1, "#F49AB0"));
      });
      for (let xx = 116; xx < gw; xx += 1) fill(xx, Math.max(48, Math.min(Math.floor(50 + 0.02 * (xx - 152) ** 2), 56)), xx + 1, 57, "#2E5650");
      fill(126, 18, 176, 48, "#1B1C2E");
      fill(128, 20, 174, 46, "#2F2A55");
      fill(129, 21, 137, 25, "#E5484D");
      [[142, 18, "#FFF4DE"], [132, 26, "#F49AB0"], [150, 20, "#9AD1E0"], [136, 14, "#FFD166"], [146, 24, "#FFF4DE"], [131, 20, "#F49AB0"]]
        .forEach(([lx, length, color], index) => fill(lx, 28 + index * 3, Math.min(lx + length, 173), 29 + index * 3, color));
      stamp(HEART, { r: "#C2456E" }, 166, 38);
      fill(149, 48, 153, 53, "#1B1C2E");
      fill(141, 53, 161, 55, "#1B1C2E");
      [[24, 12, C.room], [56, 6, C.danmaku], [92, 22, "#D9902F"]].forEach(([bx, by, color]) => stamp(BUBBLE, { o: "#1B1C2E", w: "#FFF4DE", s: color }, bx, by));
      grid.forEach((row, ry) => {
        let start = 0;
        for (let column = 1; column <= gw; column += 1) {
          if (column === gw || row[column] !== row[start]) {
            rect(p, start * unit, y + ry * unit, (column - start) * unit, unit, row[start]);
            start = column;
          }
        }
      });
      text(p, "LIVE", 130 * unit, y + 21 * unit + 2, 12, "#FFFFFF");
    }
    return y + gh * unit;
  };

  // ---------- sections ----------
  const chapter = (p, y, dark, tag, english, title, lead, sub) => {
    const ink = dark ? C.light : C.ink, muted = dark ? C.lightMuted : C.inkMuted;
    y += 12;
    const tagWidth = measure(p, tag, 24) + 24;
    rect(p, PAD, y, tagWidth, 36, dark ? C.pink : C.ink);
    text(p, tag, PAD + 12, y + 6, 24, dark ? C.navy : C.light);
    text(p, english, W - PAD, y + 6, 24, muted, "right");
    y += 52;
    y = para(p, title, PAD, y, CW, 48, ink, 60);
    if (lead) y = para(p, lead, PAD, y + 12, CW, 36, dark ? C.pink : C.accent, 48);
    const noteSize = p.noteSize || 24;
    if (sub) y = para(p, sub, PAD, y + 8, CW, noteSize, muted, noteSize * 1.5);
    return y;
  };

  const AVATAR = 120;
  const avatarFrame = (p, image, cx, y, label) => {
    const x = Math.round(cx - AVATAR / 2);
    frame(p, x, y, AVATAR, AVATAR, C.navyPanel, C.pink);
    if (p.draw && image) {
      p.ctx.imageSmoothingEnabled = true;
      p.ctx.imageSmoothingQuality = "high";
      p.ctx.drawImage(image, x, y, AVATAR, AVATAR);
      p.ctx.imageSmoothingEnabled = false;
    } else {
      // Pixel silhouette when the profile picture is missing.
      const unit = AVATAR / 16;
      rect(p, x + 6 * unit, y + 3 * unit, 4 * unit, 4 * unit, C.lightMuted);
      rect(p, x + 5 * unit, y + 4 * unit, 6 * unit, 2 * unit, C.lightMuted);
      rect(p, x + 4 * unit, y + 8 * unit, 8 * unit, unit, C.lightMuted);
      rect(p, x + 3 * unit, y + 9 * unit, 10 * unit, 5 * unit, C.lightMuted);
    }
    const lines = wrap(p, label, 260, 24).slice(0, 2);
    lines.forEach((line, index) => text(p, line, cx, y + AVATAR + 16 + index * 32, 24, C.light, "center"));
    return y + AVATAR + 16 + lines.length * 32;
  };

  const header = (p, y, report) => {
    const top = y;
    const total = report.totals.room + report.totals.danmaku;
    const fan = report.display_name || "口袋48的你";
    const member = report.member_name;
    const combo = `${fan} × ${member}`;
    let size = 48;
    while (size > 24 && measure(p, combo, size) > CW) size -= 12;
    const comboLines = wrap(p, combo, CW, size);
    const fanLines = Math.min(2, wrap(p, fan, 260, 24).length);
    const avatarsBottom = 84 + AVATAR + 16 + fanLines * 32;
    const height = avatarsBottom + 24 + comboLines.length * size * 1.25 + 12 + 48 + 48 + 24;
    background(p, top, height, C.navy);
    text(p, "POCKET48 · 年度报告", PAD, y + 24, 24, C.lightMuted);
    text(p, scopeLabel(report.scope), W - PAD, y + 24, 24, C.lightMuted, "right");
    const avatarTop = y + 84;
    avatarFrame(p, p.images && p.images.fan, W / 2 - 150, avatarTop, fan);
    avatarFrame(p, p.images && p.images.member, W / 2 + 150, avatarTop, member);
    HEART.forEach((row, ry) => Array.from(row).forEach((char, rx) => {
      if (char !== ".") rect(p, W / 2 - 21 + rx * 6, avatarTop + AVATAR / 2 - 18 + ry * 6, 6, 6, C.accent);
    }));
    let cursor = y + avatarsBottom + 24;
    comboLines.forEach((line) => { text(p, line, W / 2, cursor, size, C.light, "center"); cursor += size * 1.25; });
    text(p, `${fmt(total)}句话，说给${member}`, W / 2, cursor + 12, 36, C.pink, "center");
    text(p, `口袋48年度报告 · ${scopeLabel(report.scope)}`, W / 2, cursor + 72, 24, C.lightMuted, "center");
    return Math.ceil(top + height);
  };

  const hud = (p, y, report) => {
    const t = report.totals;
    const tiles = [
      [fmt(t.danmaku), "句直播弹幕", C.danmaku],
      [fmt(t.room), `句在${report.member_name}房间的留言`, C.room],
      [t.lives ? `${t.attended}/${t.lives}` : "—", `场${report.member_name}直播里有你`, null],
      [`${t.active_days}`, `天和她说过话（共${t.total_days}天）`, null]
    ];
    const height = 2 * 120 + 28 + 68;
    background(p, y, height, C.navy);
    const tileWidth = (W - 72 - 28) / 2;
    tiles.forEach(([value, label, chip], index) => {
      const x = 36 + (index % 2) * (tileWidth + 28), ty = y + 28 + Math.floor(index / 2) * 148;
      frame(p, x, ty, tileWidth, 120, C.navyPanel, C.navyLine);
      let vx = x + 20;
      if (chip) { rect(p, vx, ty + 32, 20, 20, chip); vx += 34; }
      let size = 60;
      while (size > 36 && measure(p, value, size) > tileWidth - (vx - x) - 20) size -= 12;
      text(p, value, vx, ty + 12 + (60 - size) / 2, size, C.light);
      wrap(p, label, tileWidth - 40, 24).slice(0, 1).forEach((line) => text(p, line, x + 20, ty + 80, 24, C.lightMuted));
    });
    return y + height;
  };

  const monthlyChart = (p, y, report) => {
    const months = report.monthly;
    const left = 44, top = 56, bottom = 80, plotWidth = CW - left;
    const columnWidth = plotWidth / months.length;
    const barWidth = Math.max(8, Math.min(22, Math.floor(columnWidth * 0.7)));
    const maxTotal = Math.max(1, ...months.map((m) => m.room + m.danmaku));
    const plotHeight = 240;
    const baseline = y + top + plotHeight;
    if (p.draw) {
      [[C.room, "房间留言"], [C.danmaku, "直播弹幕"]].forEach(([color, label], index) => {
        rect(p, PAD + index * 160, y + 8, 16, 16, color);
        text(p, label, PAD + index * 160 + 24, y + 4, 24, C.ink);
      });
      text(p, "单位：句", W - PAD, y + 4, 24, C.inkMuted, "right");
      const gridStep = niceStep(maxTotal);
      for (let value = gridStep; value <= maxTotal; value += gridStep) {
        const gy = Math.round(baseline - (value / maxTotal) * plotHeight);
        for (let dx = PAD + left; dx < PAD + CW; dx += 8) rect(p, dx, gy, 4, 2, C.creamLine);
        text(p, String(value), PAD, gy - 12, 24, C.inkMuted);
      }
      let peakIndex = 0;
      months.forEach((m, index) => { if (m.room + m.danmaku > months[peakIndex].room + months[peakIndex].danmaku) peakIndex = index; });
      months.forEach((m, index) => {
        const x = Math.round(PAD + left + index * columnWidth + (columnWidth - barWidth) / 2);
        let stackTop = baseline;
        [[m.room, C.room], [m.danmaku, C.danmaku]].forEach(([value, color]) => {
          if (!value) return;
          const h = Math.max(2, Math.round((value / maxTotal) * plotHeight / 2) * 2);
          stackTop -= h;
          rect(p, x, stackTop, barWidth, h > 4 ? h - 2 : h, color);
        });
        if (index === peakIndex && m.room + m.danmaku > 0) text(p, String(m.room + m.danmaku), x + barWidth / 2, stackTop - 30, 24, C.ink, "center");
        const month = Number(m.month.slice(5));
        if ([1, 4, 7, 10].includes(month)) text(p, String(month), x + barWidth / 2, baseline + 10, 24, C.inkMuted, "center");
        if (month === 1) text(p, m.month.slice(0, 4), x, baseline + 44, 24, C.ink);
      });
      rect(p, PAD + left, baseline + 2, plotWidth, 2, C.ink);
    }
    return baseline + bottom;
  };

  const niceStep = (max) => {
    const raw = max / 3;
    const magnitude = 10 ** Math.floor(Math.log10(Math.max(raw, 1)));
    return [1, 2, 5, 10].map((k) => k * magnitude).find((step) => step >= raw) || magnitude * 10;
  };

  const attendanceChart = (p, y, report) => {
    const months = report.monthly;
    const maxLives = Math.max(1, ...months.map((m) => m.lives));
    const step = Math.max(4, Math.min(18, Math.floor(216 / maxLives)));
    const block = Math.max(2, step - 2);
    const columnWidth = CW / months.length;
    const blockWidth = Math.max(6, Math.min(16, Math.floor(columnWidth * 0.6)));
    const top = 48, plotHeight = maxLives * step, baseline = y + top + plotHeight;
    if (p.draw) {
      rect(p, PAD, y + 8, 16, 16, C.accent); text(p, "你发了弹幕", PAD + 24, y + 4, 24, C.ink);
      rect(p, PAD + 168, y + 8, 16, 16, C.missed); text(p, "没发", PAD + 192, y + 4, 24, C.ink);
      text(p, `每格=${report.member_name}的1场直播`, W - PAD, y + 4, 24, C.inkMuted, "right");
      months.forEach((m, index) => {
        const x = Math.round(PAD + index * columnWidth + (columnWidth - blockWidth) / 2);
        for (let b = 0; b < m.lives; b += 1) rect(p, x, baseline - (b + 1) * step + (step - block), blockWidth, block, b < m.attended ? C.accent : C.missed);
        const month = Number(m.month.slice(5));
        if ([1, 4, 7, 10].includes(month)) text(p, String(month), x + blockWidth / 2, baseline + 10, 24, C.inkMuted, "center");
        if (month === 1) text(p, m.month.slice(0, 4), x, baseline + 44, 24, C.ink);
      });
      rect(p, PAD, baseline + 2, CW, 2, C.ink);
    }
    return baseline + 80;
  };

  const shareBars = (p, y, rows, yearKeys, labelWidth, valueFormatter) => {
    rows.forEach((row) => {
      const blockTop = y;
      text(p, row.label, PAD, blockTop + (yearKeys.length > 1 ? 14 : 0), 24, C.light);
      yearKeys.forEach((year, index) => {
        const ry = blockTop + index * 32;
        if (yearKeys.length > 1) text(p, year, PAD + labelWidth, ry, 24, C.lightMuted);
        const barX = PAD + labelWidth + (yearKeys.length > 1 ? 68 : 0);
        const width = Math.max(4, Math.round(row.shares[index] * 240 / 4) * 4);
        rect(p, barX, ry + 8, width, 18, index === yearKeys.length - 1 ? C.yearNew : C.yearOld);
        text(p, valueFormatter(row, index), barX + width + 12, ry, 24, C.light);
      });
      y += yearKeys.length * 32 + 18;
    });
    return y;
  };

  const delaySection = (p, y, report) => {
    const years = Object.keys(report.delay);
    const maxShare = Math.max(...years.flatMap((year) => {
      const total = report.delay[year].buckets.reduce((sum, b) => sum + b.count, 0) || 1;
      return report.delay[year].buckets.map((b) => b.count / total);
    }), 0.01);
    const rows = report.delay[years[0]].buckets.map((bucket, index) => ({
      label: bucket.label,
      counts: years.map((year) => report.delay[year].buckets[index].count),
      shares: years.map((year) => {
        const total = report.delay[year].buckets.reduce((sum, b) => sum + b.count, 0) || 1;
        return report.delay[year].buckets[index].count / total / maxShare;
      }),
      raw: years.map((year) => {
        const total = report.delay[year].buckets.reduce((sum, b) => sum + b.count, 0) || 1;
        return report.delay[year].buckets[index].count / total;
      })
    }));
    y = shareBars(p, y + 16, rows, years, 148, (row, index) => `${Math.round(row.raw[index] * 100)}%（${row.counts[index]}场）`);
    const tileWidth = (CW - 28) / 2;
    [[`${report.lines_per_live.mean}句`, "到场后平均每场的弹幕"], [`${report.lines_per_live.max}句`, "单场最多"]].forEach(([value, label], index) => {
      const x = PAD + 4 + index * (tileWidth + 28);
      frame(p, x, y + 16, tileWidth - 8, 104, C.navyPanel, C.navyLine);
      text(p, value, x + 16, y + 26, 48, C.pink);
      text(p, label, x + 16, y + 82, 24, C.light);
    });
    return y + 136;
  };

  const heatColor = (count) => HEAT.reduce((color, [threshold, step]) => (count >= threshold ? step : color), HEAT[0][1]);

  const calendar = (p, y, report, year) => {
    const cell = 10, gap = 12;
    const first = new Date(Date.UTC(year, 0, 1));
    const last = new Date(Math.min(Date.UTC(year, 11, 31), Date.parse(`${report.data_end}T00:00:00Z`)));
    const offset = (first.getUTCDay() + 6) % 7;
    const streak = report.longest_streak;
    const activeInYear = Object.keys(report.daily).filter((day) => day.startsWith(String(year))).length;
    text(p, String(year), PAD, y, 36, C.ink);
    text(p, `${activeInYear}天有发言`, W - PAD, y + 10, 24, C.inkMuted, "right");
    const top = y + 84;
    let streakMin = null, streakMax = null;
    for (let d = new Date(first); d <= last; d.setUTCDate(d.getUTCDate() + 1)) {
      const dayIndex = Math.round((d - first) / 86400000) + offset;
      const column = Math.floor(dayIndex / 7), row = dayIndex % 7;
      const key = d.toISOString().slice(0, 10);
      rect(p, PAD + column * gap, top + row * gap, cell, cell, heatColor(report.daily[key] || 0));
      if (d.getUTCDate() === 1 && d.getUTCMonth() % 2 === 0) text(p, String(d.getUTCMonth() + 1), PAD + column * gap, top - 30, 24, C.inkMuted);
      if (streak.start && key >= streak.start && key <= streak.end) {
        streakMin = streakMin === null ? column : Math.min(streakMin, column);
        streakMax = streakMax === null ? column : Math.max(streakMax, column);
      }
    }
    if (streakMin !== null) rect(p, PAD + streakMin * gap, top + 7 * gap + 2, (streakMax - streakMin + 1) * gap - 2, 4, C.ink);
    return top + 7 * gap + 24;
  };

  const hoursChart = (p, y, report) => {
    const hours = report.hours;
    const total = hours.reduce((a, b) => a + b, 0) || 1;
    const columnWidth = CW / 24, barWidth = 18, plotHeight = report.plotHeight || 200;
    const maxShare = Math.max(...hours) / total || 1;
    const baseline = y + 48 + plotHeight;
    let peak = 0;
    hours.forEach((value, hour) => { if (value > hours[peak]) peak = hour; });
    hours.forEach((value, hour) => {
      const share = value / total;
      const h = value ? Math.max(2, Math.round((share / maxShare) * plotHeight / 4) * 4) : 0;
      const x = Math.round(PAD + hour * columnWidth + (columnWidth - barWidth) / 2);
      rect(p, x, baseline - h, barWidth, h, hour === peak ? C.pink : "#B0657F");
      if (hour % 3 === 0) text(p, String(hour), x + barWidth / 2, baseline + 10, 24, C.lightMuted, "center");
      if (hour === peak) text(p, `${Math.round(share * 100)}%`, Math.max(PAD + 24, x + barWidth / 2), baseline - h - 30, 24, C.light, "center");
    });
    rect(p, PAD, baseline + 2, CW, 2, C.lightMuted);
    return baseline + 56;
  };

  const phraseSection = (p, y, report, note = `“口头禅”＝ 你比其他看${report.member_name}的粉丝更常说的话，“多N倍”是领先大家的倍数。`) => {
    const items = (report.phrases && report.phrases.items) || [];
    if (items.length) {
      const maxLift = Math.max(1, ...items.map((item) => item.lift));
      const rows = items.map((item) => ({
        label: item.phrase,
        counts: [item.total],
        raw: [item.lift],
        shares: [item.lift / maxLift]
      }));
      y = shareBars(p, y + 16, rows, [""], 140, (row) => `${row.counts[0]}次 · 多${Math.round(row.raw[0])}倍`);
      y = para(p, note, PAD, y, CW, 24, C.lightMuted);
    }
    if (report.ha.count) {
      const haText = `一共打出${fmt(report.ha.count)}个“哈”，最长一次连打${report.ha.longest}个`;
      const lines = wrap(p, haText, CW - 48, 24);
      const h = 72 + lines.length * 36;
      frame(p, PAD + 4, y + 24, CW - 8, h, C.navyPanel, C.navyLine);
      text(p, `${fmt(report.ha.count)}个“哈”`, PAD + 24, y + 36, 48, C.pink);
      lines.forEach((line, index) => text(p, line, PAD + 24, y + 96 + index * 36, 24, C.light));
      y += h + 36;
    }
    return y;
  };

  const giftMonthChart = (p, y, report) => {
    const gifts = report.gifts;
    const useChicken = gifts.chicken_total !== null && gifts.chicken_total !== undefined;
    const months = gifts.monthly;
    const values = months.map((month) => (useChicken ? month.chicken : month.items));
    const max = Math.max(1, ...values);
    const columnWidth = CW / months.length;
    const barWidth = Math.max(8, Math.min(22, Math.floor(columnWidth * 0.7)));
    const plotHeight = 160, baseline = y + 48 + plotHeight;
    text(p, useChicken ? "每月送出的鸡腿" : "每月送出的礼物（份）", PAD, y + 4, 24, C.inkMuted);
    let peak = 0;
    values.forEach((value, index) => { if (value > values[peak]) peak = index; });
    months.forEach((month, index) => {
      const x = Math.round(PAD + index * columnWidth + (columnWidth - barWidth) / 2);
      const h = values[index] ? Math.max(4, Math.round(values[index] / max * plotHeight / 4) * 4) : 0;
      rect(p, x, baseline - h, barWidth, h, C.accent);
      if (index === peak && values[index]) text(p, fmt(values[index]), x + barWidth / 2, baseline - h - 30, 24, C.ink, "center");
      const monthNumber = Number(month.month.slice(5));
      if ([1, 4, 7, 10].includes(monthNumber)) text(p, String(monthNumber), x + barWidth / 2, baseline + 10, 24, C.inkMuted, "center");
      if (monthNumber === 1) text(p, month.month.slice(0, 4), x, baseline + 44, 24, C.ink);
    });
    rect(p, PAD, baseline + 2, CW, 2, C.ink);
    return baseline + 88;
  };

  const giftSection = (p, y, report) => {
    if (report.gifts.monthly) y = giftMonthChart(p, y, report);
    const top = report.gifts.top;
    const byChicken = top.some((gift) => gift.chicken);
    const value = (gift) => (byChicken ? gift.chicken || 0 : gift.count);
    const max = Math.max(1, ...top.map(value));
    if (top.length) {
      text(p, byChicken ? "花鸡腿最多的礼物" : "送得最多的礼物", PAD, y, 24, C.inkMuted);
      y += 44;
    }
    top.forEach((gift) => {
      const name = wrap(p, gift.name, 150, 24)[0];
      text(p, name, PAD, y + 4, 24, C.ink);
      rect(p, PAD + 160, y + 12, Math.max(4, Math.round(value(gift) / max * 240 / 4) * 4), 18, C.accent);
      text(p, `×${fmt(gift.count)}${gift.chicken ? ` · ${fmt(gift.chicken)}鸡腿` : ""}`, PAD + 416, y + 4, 24, C.ink);
      y += 44;
    });
    const items = report.gifts.score_items || [];
    if (report.gifts.score_total && items.length) {
      // Election score gifts are counted in 分, not 鸡腿, so they get their own card.
      const lines = items.map((item) => `${item.name} ×${fmt(item.count)}　${fmt(item.score)}分`);
      const peak = report.gifts.score_peak_day;
      if (peak) lines.push(`送积分最多的一天：${chinaDate(peak.date)}，${fmt(peak.score)}分`);
      const h = 132 + lines.length * 36;
      frame(p, PAD + 4, y + 24, CW - 8, h, C.creamPanel, C.ink);
      text(p, "积分礼物", PAD + 24, y + 40, 24, C.inkMuted);
      text(p, `${fmt(report.gifts.score_total)}分`, PAD + 24, y + 72, 48, C.accent);
      text(p, "总选积分，不计入鸡腿", W - PAD - 24, y + 88, 24, C.inkMuted, "right");
      lines.forEach((line, index) => text(p, line, PAD + 24, y + 140 + index * 36, 24, C.ink));
      y += h + 40;
    }
    return y + 8;
  };

  const topLivesSection = (p, y, report) => {
    report.top_lives.forEach((live, index) => {
      const quoteLines = live.quotes.flatMap((quote) => wrap(p, `▸ ${quote}`, CW - 64, 24));
      const meta = `${chinaDate(live.started_at)} · ${live.nicknames.join(" → ")}`;
      const metaLines = wrap(p, meta, CW - 40, 24);
      const h = 64 + metaLines.length * 36 + 24 + quoteLines.length * 36 + 24;
      const x = PAD + 4, top = y + 28;
      frame(p, x, top, CW - 8, h, C.creamPanel, C.ink);
      const rank = `No.${index + 1}`;
      rect(p, x + 20, top + 18, measure(p, rank, 24) + 20, 36, C.accent);
      text(p, rank, x + 30, top + 24, 24, "#FFFFFF");
      const titleX = x + 20 + measure(p, rank, 24) + 36;
      const countText = `${live.count}句`;
      const titleRoom = CW - 8 - (titleX - x) - measure(p, countText, 36) - 40;
      const title = wrap(p, `「${live.title}」`, titleRoom, 36)[0];
      text(p, title, titleX, top + 12, 36, C.ink);
      text(p, countText, x + CW - 28, top + 12, 36, C.accent, "right");
      let ly = top + 64;
      metaLines.forEach((line) => { text(p, line, x + 20, ly, 24, C.inkMuted); ly += 36; });
      if (quoteLines.length) {
        rect(p, x + 20, ly + 8, CW - 48, quoteLines.length * 36 + 16, "#2F2A55");
        quoteLines.forEach((line, qi) => text(p, line, x + 36, ly + 16 + qi * 36, 24, C.light));
      }
      y = top + h + 8;
    });
    return y + 24;
  };

  const footer = (p, y, report) => {
    const notes = [
      `数据：口袋48公开回放弹幕、msg48.org 公开房间存档。只统计你在${report.member_name}房间的留言和她直播里的弹幕，时间按北京时间，发言不含表情、礼物和翻牌。`,
      "弹幕按你用过的昵称在对应时间段内匹配，可能有遗漏。"
    ];
    if (report.notes && report.notes.archive_truncated) notes.push("你的房间留言超过1万条，只统计了最早的1万条。");
    if (report.notes && report.notes.unreadable_lives) notes.push(`有${report.notes.unreadable_lives}场回放的弹幕暂时读不到，没有计入。`);
    const noteText = notes.join("");
    const lines = wrap(p, noteText, CW, 24);
    const extra = p.interactive ? 84 : 0;
    const h = 300 + extra + lines.length * 36 + 48;
    background(p, y, h, C.navy);
    text(p, "下一句，明年见", W / 2, y + 40, 48, C.light, "center");
    // A pixel "button" so people who only see the PNG know where to make their own.
    // On the share page the same spots become clickable (see addHotspots).
    const cta = "▶ 生成你的口袋48年度报告";
    const buttonWidth = Math.ceil(measure(p, cta, 36) + 64);
    const buttonX = Math.round((W - buttonWidth) / 2);
    frame(p, buttonX, y + 120, buttonWidth, 64, C.pink, C.light);
    text(p, cta, W / 2, y + 134, 36, C.navy, "center");
    if (p.draw && p.hotspots) p.hotspots.push({ action: "create", x: buttonX - 4, y: y + 116, w: buttonWidth + 8, h: 72 });
    text(p, "p48.ruokezhang.com/report", W / 2, y + 208, 24, C.pink, "center");
    if (p.interactive) {
      const download = "⬇ 下载这张海报";
      const downloadWidth = Math.ceil(measure(p, download, 24) + 48);
      const downloadX = Math.round((W - downloadWidth) / 2);
      frame(p, downloadX, y + 256, downloadWidth, 48, C.navyPanel, C.lightMuted);
      text(p, download, W / 2, y + 268, 24, C.light, "center");
      if (p.draw && p.hotspots) p.hotspots.push({ action: "download", x: downloadX - 4, y: y + 252, w: downloadWidth + 8, h: 56 });
    }
    rect(p, PAD, y + 268 + extra, CW, 2, C.navyLine);
    lines.forEach((line, index) => text(p, line, PAD, y + 284 + extra + index * 36, 24, C.lightMuted));
    return y + h;
  };

  // Each section knows how to measure itself; the first pass measures, the second draws.
  const layout = (p, report) => {
    let y = 0;
    y = header(p, y, report);
    y = scene(p, y);
    y = hud(p, y, report);
    let dark = true;
    const section = (wantDark, render) => {
      if (dark !== wantDark) { y = divider(p, y, dark ? C.navy : C.cream, wantDark ? C.navy : C.cream); dark = wantDark; }
      const start = y;
      const body = { ...p, draw: false };
      const end = render(body, start) + 24;
      background(p, start, end - start, wantDark ? C.navy : C.cream);
      render(p, start);
      y = end;
    };
    const t = report.totals;
    const peak = report.monthly.reduce((best, m) => (m.room + m.danmaku > best.room + best.danmaku ? m : best), report.monthly[0]);
    section(false, (q, sy) => {
      let yy = chapter(q, sy, false, "CH.1", "CHAT LOG", "每个月，你说了多少话？",
        peak && peak.room + peak.danmaku ? `最热闹的是${peak.month.slice(0, 4)}年${Number(peak.month.slice(5))}月：${peak.room + peak.danmaku}句` : "这段时间还没有发言",
        `在${report.member_name}房间留言${fmt(t.room)}句，在她的直播里发弹幕${fmt(t.danmaku)}句。`);
      return monthlyChart(q, yy + 24, report);
    });
    if (t.lives && t.attended) {
      section(false, (q, sy) => {
        const rate = Math.round(t.attended / t.lives * 100);
        let yy = chapter(q, sy, false, "CH.2", "ATTENDANCE", `${report.member_name}开播，你在不在？`,
          `到场率${rate}%`, `她开了${t.lives}场直播，你在${t.attended}场里发过弹幕。只要发过一条就算“在场”。`);
        return attendanceChart(q, yy + 24, report);
      });
    }
    if (Object.keys(report.delay).length) {
      const years = Object.keys(report.delay);
      const medians = years.map((year) => (years.length > 1 ? `${year}年` : "") + `${report.delay[year].median_minutes}分钟`).join("，");
      section(true, (q, sy) => {
        let yy = chapter(q, sy, true, "CH.3", "ON TIME", "开播后多久到？",
          `一半的场次在开播后${medians}内就到`, "按你在每场直播发出第一条弹幕的时间算。");
        return delaySection(q, yy, report);
      });
    }
    section(false, (q, sy) => {
      const streak = report.longest_streak;
      let yy = chapter(q, sy, false, "CH.4", "CHECK-IN", "打卡日历",
        streak.days ? `最长连续${streak.days}天没断过` : "", streak.days ? `${chinaDate(streak.start)}—${chinaDate(streak.end)}（日历下方黑线）。每格是一天，颜色越深那天说得越多。` : "");
      report.years.forEach((year) => { yy = calendar(q, yy + 28, report, year); });
      ["0", "1—4", "5—14", "15—39", "40+"].forEach((label, index) => {
        const lx = PAD + index * 112;
        rect(q, lx, yy + 14, 16, 16, HEAT[index][1]);
        text(q, label, lx + 24, yy + 8, 24, C.inkMuted);
      });
      return yy + 48;
    });
    section(true, (q, sy) => {
      const hours = report.hours;
      let peakHour = 0;
      hours.forEach((value, hour) => { if (value > hours[peakHour]) peakHour = hour; });
      let yy = chapter(q, sy, true, "CH.5", "TIME OF DAY", "你几点在说话？", `最常在${peakHour}点`, "按北京时间统计，包含房间留言和弹幕。");
      return hoursChart(q, yy + 24, report);
    });
    if (report.phrases && report.phrases.items && (report.phrases.items.length || report.ha.count)) {
      section(true, (q, sy) => {
        let yy = chapter(q, sy, true, "CH.6", "CATCHPHRASE", "你的口头禅", "", "");
        return phraseSection(q, yy, report);
      });
    }
    const gifts = report.gifts;
    if (gifts && gifts.top.length) {
      section(false, (q, sy) => {
        const chicken = gifts.chicken_total !== null && gifts.chicken_total !== undefined;
        let yy = chapter(q, sy, false, "CH.7", "GIFTS", `送给${report.member_name}的礼物`,
          chicken ? `一共${fmt(gifts.chicken_total)}个鸡腿` : `一共${fmt(gifts.live_items + gifts.room_items)}份`,
          `${fmt(gifts.live_items + gifts.room_items)}份礼物：直播里送礼${gifts.live_times}次，房间里送礼${gifts.room_times}次。`
            + (chicken && gifts.unpriced_items ? `有${gifts.unpriced_items}份礼物没查到价格，没算进鸡腿。` : ""));
        return giftSection(q, yy + 20, report);
      });
    }
    if (report.top_lives.length) {
      section(true, (q, sy) => {
        let yy = chapter(q, sy, true, "CH.8", "BEST LIVES", "直播间名场面", `一场最多刷了${report.top_lives[0].count}句`, "按单场弹幕数排的前三名，各摘几句。");
        return topLivesSection(q, yy, report);
      });
    }
    const fanRank = report.fan_rank;
    if (fanRank) {
      section(true, (q, sy) => {
        let yy = chapter(q, sy, true, "CH.9", "FAN RANK", `你是${report.member_name}的第几号粉丝？`, `第${fmt(fanRank.rank)}号`,
          `按她直播里的弹幕句数排：${fmt(fanRank.fans)}位发过弹幕的人里${fanRank.rank === 1 ? "你是全场第一" : `你排第${fmt(fanRank.rank)}，超过了${fanRank.beats_percent}%的人`}。改过名的人按账号合并。`);
        frame(q, PAD + 4, yy + 24, CW - 8, 200, C.navyPanel, C.pink);
        text(q, `No.${fmt(fanRank.rank)}`, W / 2, yy + 56, 96, C.pink, "center");
        text(q, `共${fmt(fanRank.fans)}人`, W / 2, yy + 172, 24, C.lightMuted, "center");
        return yy + 240;
      });
    }
    const buddies = report.buddies || [];
    if (buddies.length) {
      section(false, (q, sy) => {
        let yy = chapter(q, sy, false, "CH.10", "BUDDIES", "你的同担搭子", `你和${buddies[0].name}在${buddies[0].lives}场直播里一起发弹幕`,
          "和你在同一场直播里发过弹幕的场次最多的人，改过名的按账号合并。");
        yy += 28;
        const most = Math.max(1, ...buddies.map((buddy) => buddy.lives));
        buddies.forEach((buddy) => {
          text(q, wrap(q, buddy.name, 220, 24)[0], PAD, yy + 4, 24, C.ink);
          rect(q, PAD + 236, yy + 12, Math.max(4, Math.round(buddy.lives / most * 300 / 4) * 4), 18, C.accent);
          text(q, `${buddy.lives}场`, W - PAD, yy + 4, 24, C.ink, "right");
          yy += 44;
        });
        return yy + 8;
      });
    }
    const superBuddies = report.super_buddies;
    const oshiRule = "在一位成员的5场以上直播里发了30句以上弹幕，或在她房间留言30条以上，并且占你在所有成员那里发言的5%以上，算推她。按账号认人。";
    if (superBuddies && superBuddies.buddies.length) {
      section(true, (q, sy) => {
        const best = superBuddies.buddies[0];
        let yy = chapter(q, sy, true, "CH.11", "SUPER BUDDIES", "你的超级搭子",
          `你和${best.name}同推${best.shared.length}位成员`,
          `你推的成员：${superBuddies.oshi.join("、")}。${oshiRule}同推2位是搭子，3位以上是超级搭子。`);
        yy += 16;
        superBuddies.buddies.forEach((buddy) => {
          const badge = buddy.shared.length >= 3 ? "超级搭子" : "搭子";
          const badgeWidth = measure(q, badge, 24) + 20;
          rect(q, PAD, yy + 6, badgeWidth, 36, buddy.shared.length >= 3 ? C.pink : C.navyPanel);
          text(q, badge, PAD + 10, yy + 12, 24, buddy.shared.length >= 3 ? C.navy : C.light);
          text(q, wrap(q, buddy.name, CW - badgeWidth - 16, 36)[0], PAD + badgeWidth + 16, yy, 36, C.light);
          yy += 52;
          wrap(q, `同推 ${buddy.shared.join("、")}`, CW, 24).forEach((line) => {
            text(q, line, PAD, yy, 24, C.lightMuted);
            yy += 36;
          });
          yy += 20;
        });
        return yy;
      });
    } else if (superBuddies && superBuddies.oshi.length === 1 && superBuddies.oshi[0] === report.member_name) {
      section(true, (q, sy) => {
        let yy = chapter(q, sy, true, "CH.11", "ONLY YOU", `你是${report.member_name}的唯推`,
          `你在成员那里说的话，${superBuddies.share}%都给了她`, `${oshiRule}你只推她一个，所以没有同推的搭子。`);
        frame(q, PAD + 4, yy + 24, CW - 8, 168, C.navyPanel, C.pink);
        text(q, `${superBuddies.share}%`, W / 2, yy + 56, 96, C.pink, "center");
        return yy + 216;
      });
    }
    if (dark === false) { y = divider(p, y, C.cream, C.navy); }
    y = footer(p, y, report);
    return y;
  };

  // ---------- member report ----------
  const lastYearOf = (report) => report.last_year || { totals: {}, room_kinds: {}, monthly: [], gifts: {} };
  const yoy = (current, previous, year) => {
    if (!previous) return current ? "" : "";
    const change = Math.round((current - previous) / previous * 100);
    if (change === 0) return `与${year}年同期持平`;
    return `比${year}年同期${change > 0 ? "+" : "−"}${Math.abs(change)}%`;
  };

  // The scene is the banner behind the avatar, which hangs over its bottom edge.
  const memberHeader = (p, y, report) => {
    const top = y;
    background(p, top, 72, C.navy);
    text(p, "POCKET48 · 成员年报", PAD, y + 24, 24, C.lightMuted);
    text(p, String(report.year), W - PAD, y + 24, 24, C.lightMuted, "right");
    const sceneBottom = scene(p, top + 72);
    const avatarTop = sceneBottom - 84;
    if (p.draw) {
      // Fade the scene into the header colour so the avatar does not straddle a hard edge.
      const fadeTop = avatarTop - 36;
      const fade = p.ctx.createLinearGradient(0, fadeTop, 0, sceneBottom);
      fade.addColorStop(0, "rgba(38, 40, 64, 0)");
      fade.addColorStop(1, C.navy);
      p.ctx.fillStyle = fade;
      p.ctx.fillRect(0, fadeTop, W, sceneBottom - fadeTop);
    }
    const height = avatarTop - top + AVATAR + 16 + 32 + 16 + 36 + 12 + 36 + 24;
    background(p, sceneBottom, top + height - sceneBottom, C.navy);
    let cursor = avatarFrame(p, p.images && p.images.member, W / 2, avatarTop, report.member_name) + 16;
    text(p, `${report.group_name} ${report.team_name}`.trim(), W / 2, cursor, 24, C.lightMuted, "center");
    text(p, `口袋48成员年报 · ${report.year} · 截至${chinaDate(report.data_end)}`, W / 2, cursor + 36 + 12, 24, C.lightMuted, "center");
    return Math.ceil(top + height);
  };

  const TILE_H = 152;
  const tileGrid = (p, y, tiles) => {
    const rows = Math.ceil(tiles.length / 2);
    const height = rows * TILE_H + (rows - 1) * 28 + 28 + 40;
    background(p, y, height, C.navy);
    const tileWidth = (W - 72 - 28) / 2;
    tiles.forEach(([value, label, change], index) => {
      const x = 36 + (index % 2) * (tileWidth + 28), ty = y + 28 + Math.floor(index / 2) * (TILE_H + 28);
      frame(p, x, ty, tileWidth, TILE_H, C.navyPanel, C.navyLine);
      let size = 60;
      while (size > 36 && measure(p, value, size) > tileWidth - 40) size -= 12;
      text(p, value, x + 20, ty + 12 + (60 - size) / 2, size, C.light);
      text(p, wrap(p, label, tileWidth - 40, 24)[0], x + 20, ty + 80, 24, C.lightMuted);
      if (change) text(p, change, x + 20, ty + 114, 24, C.pink);
    });
    return y + height;
  };

  const monthBars = (p, y, months, values, previousValues, label, color, unit, previousYear) => {
    const max = Math.max(1, ...values, ...previousValues);
    const columnWidth = CW / months.length;
    const barWidth = Math.max(6, Math.min(16, Math.floor(columnWidth * 0.36)));
    // 116 leaves room for the tallest bar's value label below the legend row.
    const plotHeight = 160, baseline = y + 116 + plotHeight;
    text(p, label, PAD, y + 4, 24, C.inkMuted);
    rect(p, PAD, y + 48, 16, 16, C.creamLine); text(p, `${previousYear}年`, PAD + 24, y + 42, 24, C.inkMuted);
    rect(p, PAD + 120, y + 48, 16, 16, color); text(p, `${previousYear + 1}年`, PAD + 144, y + 42, 24, C.ink);
    let peak = 0;
    values.forEach((value, index) => { if (value > values[peak]) peak = index; });
    months.forEach((month, index) => {
      const x = Math.round(PAD + index * columnWidth + columnWidth / 2 - barWidth);
      const bar = (value) => (value ? Math.max(4, Math.round(value / max * plotHeight / 4) * 4) : 0);
      const previousHeight = bar(previousValues[index] || 0), h = bar(values[index]);
      rect(p, x, baseline - previousHeight, barWidth, previousHeight, C.creamLine);
      rect(p, x + barWidth, baseline - h, barWidth, h, color);
      if (index === peak && values[index]) text(p, `${fmt(values[index])}${unit}`, x + barWidth, baseline - h - 30, 24, C.ink, "center");
      text(p, `${Number(month.slice(5))}月`, x + barWidth, baseline + 10, 24, C.inkMuted, "center");
    });
    rect(p, PAD, baseline + 2, CW, 2, C.ink);
    return baseline + 56;
  };

  const moodScoreChart = (p, y, months) => {
    const columnWidth = CW / months.length;
    const barWidth = Math.max(8, Math.min(24, Math.floor(columnWidth * 0.5)));
    const plotHeight = 120, baseline = y + 84 + plotHeight;
    text(p, "每月心情分（0到100）", PAD, y + 4, 24, C.inkMuted);
    months.forEach((m, index) => {
      const center = Math.round(PAD + index * columnWidth + columnWidth / 2);
      text(p, `${Number(m.month.slice(5))}月`, center, baseline + 10, 24, C.inkMuted, "center");
      if (m.score === null || m.score === undefined) return;
      const h = Math.max(4, Math.round(m.score / 100 * plotHeight / 4) * 4);
      rect(p, center - barWidth / 2, baseline - h, barWidth, h, C.accent);
      text(p, String(m.score), center, baseline - h - 30, 24, C.ink, "center");
    });
    rect(p, PAD, baseline, CW, 2, C.ink);
    return baseline + 56;
  };

  // Names get their own full-width line so long nicknames are never cut off.
  const rankBars = (p, y, title, rows, dark, numbered = true) => {
    const ink = dark ? C.light : C.ink, muted = dark ? C.lightMuted : C.inkMuted;
    const max = Math.max(1, ...rows.map((row) => row.value));
    // Bars fill the row up to the widest caption, which sits against the right edge.
    const barMax = CW - Math.max(0, ...rows.map((row) => measure(p, row.caption, 24))) - 20;
    if (title) { text(p, title, PAD, y, 24, muted); y += 44; }
    rows.forEach((row, index) => {
      const nameLines = wrap(p, numbered ? `${index + 1}. ${row.label}` : row.label, CW, 24);
      nameLines.forEach((line, li) => text(p, line, PAD, y + li * 32, 24, ink));
      y += nameLines.length * 32;
      rect(p, PAD, y + 6, Math.max(4, Math.round(row.value / max * barMax / 4) * 4), 16, dark ? C.pink : C.accent);
      text(p, row.caption, W - PAD, y, 24, muted, "right");
      y += 44;
    });
    return y + 8;
  };

  // Emotions and topics as tightly stacked bands in the poster's own sand tones. The darker
  // part of a band is its bar, ending in an accent tick, so the name, the figures and the
  // one-sentence summary all sit inside it.
  const summaryRows = (p, y, title, rows) => {
    if (title) { text(p, title, PAD, y, 24, C.inkMuted); y += 44; }
    rows.forEach((row, index) => {
      const noteLines = row.note ? wrap(p, row.note, CW - 32, 18) : [];
      const height = 56 + noteLines.length * 26;
      // The bar stops short of the figures on the right, so its end never runs through them.
      const fillWidth = Math.max(8, Math.round(row.fill / 100 * (CW - 248) / 4) * 4);
      rect(p, PAD, y, CW, height, index % 2 ? "#FBEFD6" : C.creamPanel);
      rect(p, PAD, y, fillWidth, height, C.creamLine);
      rect(p, PAD + fillWidth - 4, y, 4, 44, C.accent);
      text(p, row.label, PAD + 16, y + 10, 24, C.ink);
      // Two fixed columns, so the figures line up from one band to the next.
      if (row.beats) text(p, row.beats, W - PAD - 112, y + 14, 18, C.accent, "right");
      text(p, row.share, W - PAD - 16, y + 14, 18, C.inkMuted, "right");
      noteLines.forEach((line, li) => text(p, line, PAD + 16, y + 46 + li * 26, 18, C.inkMuted));
      y += height + 4;
    });
    return y + 12;
  };

  const percentileRows = (p, y, report) => {
    const t = report.totals, pct = report.percentiles || {};
    const team = `${report.team_name || report.group_name}`;
    const perDay = (total, digits) => (t.presence_days ? (total / t.presence_days).toFixed(digits) : "0");
    const rows = [
      ["live_minutes", "直播时长", `${fmt(Math.round(t.live_minutes / 60))}小时`, `日均${perDay(t.live_minutes, 0)}分钟`],
      ["room", "房间消息", `${fmt(t.room)}条`, `日均${perDay(t.room, 1)}条`],
      ["replies", "回复粉丝", `${fmt(t.replies)}次`, `日均${perDay(t.replies, 1)}次`]
    ].filter(([key]) => key === "live_minutes" || t.room);
    rows.forEach(([key, label, value, dailyValue]) => {
      const entry = pct[key];
      if (!entry) return;
      const daily = pct[`${key}_daily`];
      text(p, label, PAD, y, 36, C.light);
      text(p, daily ? `${value} · ${dailyValue}` : value, W - PAD, y, 36, C.pink, "right");
      y += 56;
      [[entry.all, "超过全部成员"], [entry.team_size > 1 ? entry.team : null, `超过${team}成员`],
        [daily ? daily.all : null, "按日均超过全部成员"]].forEach(([share, caption]) => {
        if (share === null || share === undefined) return;
        text(p, caption, PAD, y, 24, C.lightMuted);
        rect(p, PAD + 260, y + 6, 240, 16, C.navyLine);
        rect(p, PAD + 260, y + 6, Math.max(4, Math.round(share * 2.4 / 4) * 4), 16, C.pink);
        text(p, `${share}%`, W - PAD, y, 24, C.light, "right");
        y += 40;
      });
      y += 24;
    });
    return y;
  };

  // What the live was about, from this site's own transcript summary when it has one.
  const topicLines = (p, live, width) => (live.topics && live.topics.length ? wrap(p, `在聊：${live.topics.join("、")}`, width, 24) : []);

  const bigDateCard = (p, y, title, live, metric, note) => {
    const x = PAD + 4;
    const topics = topicLines(p, live, CW - 48);
    const h = 164 + (note ? 32 : 0) + topics.length * 32 + (topics.length ? 8 : 0);
    frame(p, x, y, CW - 8, h, C.creamPanel, C.ink);
    text(p, title, x + 20, y + 16, 24, C.inkMuted);
    text(p, chinaDate(live.started_at), x + 20, y + 52, 60, C.ink);
    text(p, `${live.started_at.slice(11)} 开播`, x + 20, y + 124, 24, C.inkMuted);
    text(p, metric, x + CW - 28, y + 60, 48, C.accent, "right");
    let ty = y + 160;
    if (note) { text(p, note, x + 20, ty, 24, C.inkMuted); ty += 32; }
    topics.forEach((line) => { text(p, line, x + 20, ty, 24, C.ink); ty += 32; });
    return y + h + 28;
  };

  const liveRows = (p, y, lives, longest) => {
    lives.forEach((live, index) => {
      // The longest live's card above already says what it was about.
      const topics = longest && live.started_at === longest.started_at ? [] : topicLines(p, live, CW - 48);
      const x = PAD + 4, h = 96 + topics.length * 32 + (topics.length ? 8 : 0);
      frame(p, x, y, CW - 8, h, C.creamPanel, C.ink);
      topics.forEach((line, li) => text(p, line, x + 20, y + 96 + li * 32, 24, C.ink));
      const rank = `No.${index + 1}`;
      rect(p, x + 20, y + 30, measure(p, rank, 24) + 20, 36, C.accent);
      text(p, rank, x + 30, y + 36, 24, "#FFFFFF");
      const left = x + 20 + measure(p, rank, 24) + 40;
      text(p, chinaDate(live.started_at), left, y + 12, 36, C.ink);
      text(p, `${live.started_at.slice(11)} 开播 · ${live.minutes}分钟`, left, y + 58, 24, C.inkMuted);
      text(p, `${fmt(live.lines)}句`, x + CW - 28, y + 24, 48, C.accent, "right");
      y += h + 24;
    });
    return y;
  };

  const PARTNER_METRICS = [
    ["room_from", "来房间"], ["room_to", "去TA房间"],
    ["danmaku_from", "来直播"], ["danmaku_to", "去TA直播"], ["mention", "提到TA"]
  ];

  const partnerSection = (p, y, report) => {
    const previousYear = lastYearOf(report).year;
    const columnWidth = (CW - 48) / PARTNER_METRICS.length;
    report.partners.forEach((partner, index) => {
      // A one-sentence story about the two of them, when there is one, closes the card.
      const story = (report.pair_stories || {})[partner.member_pocket_id];
      const storyLines = story ? wrap(p, story, CW - 8 - 64, 22) : [];
      const h = 152 + (storyLines.length ? storyLines.length * 32 + 20 : 0);
      const x = PAD + 4, top = y + 20;
      frame(p, x, top, CW - 8, h, C.navyPanel, index < 3 ? C.pink : C.navyLine);
      if (storyLines.length) {
        rect(p, x + 24, top + 152, 4, storyLines.length * 32, C.pink);
        storyLines.forEach((line, lineIndex) => text(p, line, x + 40, top + 152 + lineIndex * 32, 22, C.light));
      }
      text(p, `${index + 1}`, x + 20, top + 12, 36, index < 3 ? C.pink : C.lightMuted);
      text(p, partner.name, x + 72, top + 12, 36, C.light);
      text(p, `${partner.group_name} ${partner.team_name}`.trim(), x + 72 + measure(p, partner.name, 36) + 16, top + 22, 24, C.lightMuted);
      text(p, `${fmt(partner.total)}次`, x + CW - 28, top + 12, 36, C.pink, "right");
      text(p, `${previousYear}年同期${fmt(partner.last_year_total)}次`, x + CW - 28, top + 58, 18, C.lightMuted, "right");
      PARTNER_METRICS.forEach(([key, metricLabel], column) => {
        const center = Math.round(x + 20 + column * columnWidth + columnWidth / 2);
        text(p, fmt(partner[key] || 0), center, top + 86, 24, partner[key] ? C.light : C.navyLine, "center");
        text(p, metricLabel, center, top + 118, 18, C.lightMuted, "center");
      });
      y = top + h + 8;
    });
    return y + 16;
  };

  const INTIMACY_AVATAR = 72;
  const drawAvatar = (p, image, x, y, size, border) => {
    frame(p, x, y, size, size, C.navy, border);
    if (p.draw && image) {
      p.ctx.imageSmoothingEnabled = true;
      p.ctx.imageSmoothingQuality = "high";
      p.ctx.drawImage(image, x, y, size, size);
      p.ctx.imageSmoothingEnabled = false;
    }
  };
  const CROWN = ["g.....g.....g", "gg...ggg...gg", "ggg.ggggg.ggg", "ggggggggggggg", "grggggrggggrg", "ggggggggggggg"];
  // The top three stand on a podium: second, first, third, like a medal ceremony.
  const PODIUM = [
    { column: 1, avatar: 120, drop: 0, block: 80, color: "#FFD166", ink: "#8A5A0B" },
    { column: 0, avatar: 96, drop: 36, block: 68, color: "#DDE2EC", ink: "#5B6475" },
    { column: 2, avatar: 96, drop: 56, block: 48, color: "#E3A26F", ink: "#7A4520" }
  ];
  const intimacyPodium = (p, y, report) => {
    const top = y + 60;
    const columnWidth = CW / 3;
    report.intimacy.slice(0, 3).forEach((partner, place) => {
      const spot = PODIUM[place];
      const center = Math.round(PAD + spot.column * columnWidth + columnWidth / 2);
      const avatarY = top + spot.drop, avatarX = center - spot.avatar / 2;
      drawAvatar(p, p.images && p.images.partners && p.images.partners[place], avatarX, avatarY, spot.avatar, spot.color);
      if (place === 0) {
        CROWN.forEach((row, ry) => Array.from(row).forEach((char, rx) => {
          if (char !== ".") rect(p, center - 26 + rx * 4, avatarY - 36 + ry * 4, 4, 4, char === "r" ? C.accent : spot.color);
        }));
      }
      const nameY = avatarY + spot.avatar + 14;
      text(p, partner.name, center, nameY, 24, C.light, "center");
      text(p, `${partner.share.toFixed(1)}%`, center, nameY + 34, 36, C.pink, "center");
      text(p, `互动${fmt(partner.count)}次`, center, nameY + 80, 18, C.lightMuted, "center");
      const blockY = nameY + 112;
      rect(p, center - 96, blockY, 192, spot.block, spot.color);
      rect(p, center - 96, blockY, 192, 4, C.light);
      text(p, String(place + 1), center, blockY + (spot.block - 36) / 2 + 2, 36, spot.ink, "center");
    });
    return top + PODIUM[0].avatar + 14 + 112 + PODIUM[0].block;
  };
  const intimacySection = (p, y, report) => {
    y = intimacyPodium(p, y, report);
    report.intimacy.slice(3).forEach((partner, offset) => {
      const index = offset + 3;
      const x = PAD + 4, top = y + 20, h = INTIMACY_AVATAR + 32;
      frame(p, x, top, CW - 8, h, C.navyPanel, C.navyLine);
      text(p, `${index + 1}`, x + 20, top + 30, 36, C.lightMuted);
      const avatarX = x + 64;
      drawAvatar(p, p.images && p.images.partners && p.images.partners[index], avatarX, top + 16, INTIMACY_AVATAR, C.navyLine);
      const textX = avatarX + INTIMACY_AVATAR + 20;
      text(p, partner.name, textX, top + 14, 36, C.light);
      text(p, `${partner.group_name} ${partner.team_name}`.trim(), textX + measure(p, partner.name, 36) + 16, top + 24, 24, C.lightMuted);
      text(p, `${partner.share.toFixed(1)}%`, x + CW - 28, top + 14, 36, C.pink, "right");
      text(p, `互动${fmt(partner.count)}次`, textX, top + 62, 24, C.lightMuted);
      y = top + h + 8;
    });
    return y + 16;
  };

  const memberFooter = (p, y, report) => {
    const last = lastYearOf(report);
    const n = report.notes || {};
    const notes = [
      `数据：口袋48公开回放弹幕、msg48.org 公开房间存档，时间按北京时间。统计${report.year}年1月1日到${chinaDate(report.data_end)}，“同期”指${last.year}年1月1日到${chinaDate(last.data_end)}。`,
      `房间消息只算${report.member_name}在自己房间发的；房间留言粉丝按整月统计。`,
      "成员之间的直播弹幕按各自用过的昵称在对应时间段内匹配，房间留言按账号匹配，可能有遗漏。连麦记录在公开接口里查不到，没有统计。"
    ];
    notes.push("直播鸡腿按每场公开贡献榜的前20名累计，略少于实际；房间礼物来自房间存档；翻牌等其他花费没有公开记录，不计入。");
    if (report.moods) notes.push("“每个月的心情”由大模型根据房间消息判断，只反映公开说话的语气，可能有误。");
    if (n.members_scanned < n.members_total) notes.push(`排名和互动目前只包含已收录的${n.members_scanned}/${n.members_total}位在团成员。`);
    if (n.truncated_months && n.truncated_months.length) notes.push(`${n.truncated_months.join("、")}的房间消息超过1万条，只统计了前1万条。`);
    const lines = wrap(p, notes.join(""), CW, 24);
    const h = 260 + lines.length * 36 + 48;
    background(p, y, h, C.navy);
    text(p, `${report.member_name}，明年见`, W / 2, y + 40, 48, C.light, "center");
    const cta = "▶ 生成你的口袋48年度报告";
    const buttonWidth = Math.ceil(measure(p, cta, 36) + 64);
    frame(p, Math.round((W - buttonWidth) / 2), y + 120, buttonWidth, 64, C.pink, C.light);
    text(p, cta, W / 2, y + 134, 36, C.navy, "center");
    text(p, "p48.ruokezhang.com/report", W / 2, y + 208, 24, C.pink, "center");
    rect(p, PAD, y + 252, CW, 2, C.navyLine);
    lines.forEach((line, index) => text(p, line, PAD, y + 268 + index * 36, 24, C.lightMuted));
    return y + h;
  };

  const memberLayout = (p, report) => {
    // 18px is 1.5x the 12px pixel font, which stays sharp on the 2x canvas.
    p.noteSize = 18;
    // Keep a comma or full stop on the line it ends instead of letting it start the next one.
    p.hangPunctuation = true;
    const t = report.totals;
    const last = lastYearOf(report);
    const lt = last.totals;
    const ly = last.year;
    const name = report.member_name;
    let y = memberHeader(p, 0, report);
    const tiles = [
      [fmt(t.lives), `场直播${t.radio_lives ? `（电台${t.radio_lives}场）` : ""}`, yoy(t.lives, lt.lives, ly)],
      [fmt(Math.round(t.live_minutes / 60)), "小时直播时长", yoy(t.live_minutes, lt.live_minutes, ly)],
      [fmt(t.fans), "位粉丝在直播发弹幕", yoy(t.fans, lt.fans, ly)]
    ];
    // Some new members' rooms are not in the archive yet; show nothing rather than zeros.
    if (t.room) {
      tiles.splice(2, 0, [fmt(t.room), "条房间消息", yoy(t.room, lt.room, ly)], [fmt(t.replies), "次回复粉丝", yoy(t.replies, lt.replies, ly)]);
    }
    if (report.notes && report.notes.room_fans_scanned && t.room_fans) tiles.push([fmt(t.room_fans), "位粉丝在房间留言", yoy(t.room_fans, lt.room_fans, ly)]);
    y = tileGrid(p, y, tiles);
    let dark = true;
    let chapterNumber = 0;
    // Each section renders twice (measure, then draw), so number it once here.
    const section = (wantDark, render) => {
      if (dark !== wantDark) { y = divider(p, y, dark ? C.navy : C.cream, wantDark ? C.navy : C.cream); dark = wantDark; }
      const label = `CH.${++chapterNumber}`;
      const start = y;
      const end = render({ ...p, draw: false }, start, label) + 24;
      background(p, start, end - start, wantDark ? C.navy : C.cream);
      render(p, start, label);
      y = end;
    };
    if (report.percentiles) {
      section(true, (q, sy, label) => {
        const yy = chapter(q, sy, true, label, "RANKING", `${name}在全团排第几？`, "",
          `和全部在团成员、以及${report.team_name || report.group_name}的成员比较${report.year}年的数据。“超过X%”指数值比她低的成员占比。`
            + "日均按她今年第一次到最后一次有直播或房间消息之间的天数算，新加入或中途回归的成员不吃亏。");
        return percentileRows(q, yy + 32, report);
      });
    }
    const months = report.monthly.map((m) => m.month);
    const previousMonthly = (month) => (last.monthly || []).find((m) => m.month.slice(5) === month.slice(5)) || {};
    const busiest = report.monthly.reduce((best, m) => (m.room > best.room ? m : best), report.monthly[0]);
    section(false, (q, sy, label) => {
      let yy = chapter(q, sy, false, label, "CALENDAR", "每个月，她在忙什么？",
        busiest && busiest.room ? `房间最热闹的是${Number(busiest.month.slice(5))}月：${fmt(busiest.room)}条` : "",
        report.longest_streak.days ? `最长连续${report.longest_streak.days}天每天都有直播或房间消息（${chinaDate(report.longest_streak.start)}—${chinaDate(report.longest_streak.end)}）。` : "");
      yy += 24;
      if (t.room) yy = monthBars(q, yy, months, report.monthly.map((m) => m.room), months.map((m) => previousMonthly(m).room || 0), "每月房间消息（条）", C.room, "", ly);
      return monthBars(q, yy, months, report.monthly.map((m) => Math.round(m.live_minutes / 60)),
        months.map((m) => Math.round((previousMonthly(m).live_minutes || 0) / 60)), "每月直播时长（小时）", C.danmaku, "h", ly);
    });
    if (report.events && report.events.length) {
      section(true, (q, sy, label) => {
        let yy = chapter(q, sy, true, label, "TIMELINE", `${name}的${report.year}大事记`, "",
          "大模型根据房间消息和已有的直播总结整理，每个月挑两三件事，可能有遗漏或偏差。") + 28;
        report.events.forEach((event) => {
          const lines = wrap(q, event.text, CW - 100, 24);
          const rowHeight = lines.length * 34 + 18;
          rect(q, PAD + 76, yy, 4, rowHeight, C.navyLine);
          rect(q, PAD + 72, yy + 8, 12, 12, C.pink);
          text(q, `${Number(event.month.slice(5))}月`, PAD + 60, yy, 24, C.pink, "right");
          lines.forEach((line, li) => text(q, line, PAD + 100, yy + li * 34, 24, C.light));
          yy += rowHeight;
        });
        return yy;
      });
    }
    if (report.life_stories && report.life_stories.length) {
      section(false, (q, sy, label) => {
        let yy = chapter(q, sy, false, label, "LIFE", `生活篇：${name}的${report.year}`, "",
          "舞台之外的日子：大模型从房间消息里挑出的几件小事，优先写和队友之间的故事，可能有遗漏或偏差。") + 28;
        report.life_stories.forEach((story) => {
          const lines = wrap(q, story.text, CW - 100, 24);
          const rowHeight = 44 + lines.length * 34 + 22;
          rect(q, PAD + 76, yy, 4, rowHeight, C.creamLine);
          rect(q, PAD + 72, yy + 10, 12, 12, C.pink);
          text(q, `${Number(story.month.slice(5))}月`, PAD + 60, yy + 4, 24, C.pink, "right");
          text(q, story.title, PAD + 100, yy, 30, C.ink);
          lines.forEach((line, li) => text(q, line, PAD + 100, yy + 44 + li * 34, 24, C.inkMuted));
          yy += rowHeight;
        });
        return yy;
      });
    }
    const moods = report.moods;
    if (moods && moods.sessions) {
      section(false, (q, sy, label) => {
        const previousMoods = (last.moods || {}).monthly || [];
        const previousGoodBeats = (month) => (previousMoods.find((m) => m.month.slice(5) === month.slice(5)) || {}).good_beats || 0;
        const ratedMonths = moods.monthly.filter((m) => m.good_share !== null);
        const bestMonth = ratedMonths.reduce((best, m) => (m.good_share > best.good_share ? m : best), ratedMonths[0]);
        let yy = chapter(q, sy, false, label, "MOOD", "每个月的心情", bestMonth ? `心情最好的是${Number(bestMonth.month.slice(5))}月` : "",
          `把${name}在房间里连着发的消息算作一段，${report.year}年一共${fmt(moods.sessions)}段，由大模型逐段判断情绪。`
            + "下面两张图都是把这个月和所有成员的所有月份放在一起比，数字是超过了百分之多少：好心情占比看正面段落的比例，心情分看平均情绪。");
        yy = monthBars(q, yy + 24, moods.monthly.map((m) => m.month), moods.monthly.map((m) => m.good_beats || 0),
          moods.monthly.map((m) => previousGoodBeats(m.month)), "每月好心情占比（超过了百分之多少的月份）", C.accent, "%", ly);
        yy = moodScoreChart(q, yy, moods.monthly);
        const emotions = [...moods.emotions];
        const emotionsCompared = emotions.every((emotion) => emotion.beats !== null && emotion.beats !== undefined);
        if (emotionsCompared) emotions.sort((a, b) => b.beats - a.beats || b.count - a.count);
        const emotionShare = (emotion) => emotion.count / moods.sessions * 100;
        return summaryRows(q, yy, emotionsCompared ? `她的状态（和${moods.members_compared}位成员比，按超过多少人排序）` : "最常见的状态",
          emotions.map((emotion) => ({
            label: emotion.name, fill: emotionsCompared ? emotion.beats : emotionShare(emotion), note: emotion.summary,
            beats: emotionsCompared ? `超过${emotion.beats}%的成员` : "", share: `占${emotionShare(emotion).toFixed(1)}%`
          })));
      });
      const topics = moods.topics.filter((topic) => topic.name !== "其他");
      const compared = topics.every((topic) => topic.beats !== null && topic.beats !== undefined);
      if (compared) topics.sort((a, b) => b.beats - a.beats || b.share - a.share);
      section(false, (q, sy, label) => {
        const yy = chapter(q, sy, false, label, "TOPICS", "她平时在聊什么？",
          compared && topics.length ? `“${topics[0].name}”聊得比${topics[0].beats}%的成员多` : "",
          "大模型给每段消息标出聊到的话题，“占”是这个话题在她全部话题里的比例，每个话题下面是大模型总结的内容。"
            + (compared ? `按“超过多少成员”排序：在有话题数据的${moods.members_compared}位成员里，这个比例比她低的其他成员有多少。` : ""));
        return summaryRows(q, yy + 24, "", topics.map((topic) => ({
          label: topic.name, fill: compared ? topic.beats : topic.share, note: topic.summary,
          beats: compared ? `超过${topic.beats}%的成员` : "", share: `占${topic.share.toFixed(1)}%`
        })));
      });
    }
    if (report.longest_live || report.top_lives.length) {
      section(false, (q, sy, label) => {
        let yy = chapter(q, sy, false, label, "BEST LIVES", "直播之最", "",
          `${t.read_lives}场回放里一共${fmt(t.danmaku)}句弹幕${lt.danmaku ? `，${yoy(t.danmaku, lt.danmaku, ly)}` : ""}。`);
        yy += 28;
        if (report.longest_live) {
          const previous = last.longest_live;
          yy = bigDateCard(q, yy, "最长的一场", report.longest_live, `${report.longest_live.minutes}分钟`,
            previous ? `${ly}年同期最长${previous.minutes}分钟` : "");
        }
        if (report.top_lives.length) {
          text(q, "弹幕最多的三场", PAD, yy, 24, C.inkMuted);
          yy = liveRows(q, yy + 44, report.top_lives, report.longest_live);
        }
        return yy;
      });
    }
    if (t.lives) {
      section(true, (q, sy, label) => {
        let peakHour = 0;
        report.start_hours.forEach((value, hour) => { if (value > report.start_hours[peakHour]) peakHour = hour; });
        const yy = chapter(q, sy, true, label, "ON AIR", "几点开播？", report.average_start ? `平均${report.average_start}开播` : "",
          `最常在${peakHour}点那一小时开播，按北京时间统计。`);
        return hoursChart(q, yy, { hours: report.start_hours, plotHeight: 96 });
      });
    }
    if (report.top_fans.length || report.room_top_fans.length || report.replied.length) {
      section(true, (q, sy, label) => {
        let yy = chapter(q, sy, true, label, "FANS", "直播间和房间里的熟面孔", "", "");
        if (report.top_fans.length) yy = rankBars(q, yy + 24, "直播弹幕最多的粉丝", report.top_fans.map((fan) => ({ label: fan.name, value: fan.count, caption: `${fmt(fan.count)}句` })), true);
        if (report.room_top_fans.length) yy = rankBars(q, yy + 12, `在${name}房间留言最多的粉丝`, report.room_top_fans.map((fan) => ({ label: fan.name, value: fan.count, caption: `${fmt(fan.count)}条` })), true);
        if (report.replied.length) yy = rankBars(q, yy + 12, `${name}在房间回复最多的人`, report.replied.map((fan) => ({ label: fan.name, value: fan.count, caption: `${fmt(fan.count)}次` })), true);
        return yy;
      });
    }
    if (t.room) {
      section(true, (q, sy, label) => {
        let peakHour = 0;
        report.room_hours.forEach((value, hour) => { if (value > report.room_hours[peakHour]) peakHour = hour; });
        const yy = chapter(q, sy, true, label, "TIME OF DAY", "她几点在房间说话？", "", `最常在${peakHour}点，按北京时间统计房间消息。`);
        return hoursChart(q, yy, { hours: report.room_hours, plotHeight: 96 });
      });
    }
    const phrases = report.phrases.items;
    if (phrases.length) {
      section(true, (q, sy, label) => {
        let yy = chapter(q, sy, true, label, "CATCHPHRASE", `${name}的口头禅`, "",
          `${name}比其他成员更常在房间里说的话。后面是${report.year}年和${ly}年同期各说了几次。`);
        if (phrases.length) {
          const maxTotal = Math.max(1, ...phrases.map((item) => item.total));
          yy = shareBars(q, yy + 24, phrases.map((item) => ({ label: item.phrase, shares: [item.total / maxTotal] })), [""], 140,
            (row, index) => { const item = phrases.find((entry) => entry.phrase === row.label); return `${item.total}次 · 去年${item.last_year}`; });
        }
        return yy;
      });
    }
    const gifts = report.gifts;
    if (gifts.chicken_total) {
      section(false, (q, sy, label) => {
        const previous = (last.gifts || {}).chicken_total;
        let yy = chapter(q, sy, false, label, "GIFTS", `${name}收到的鸡腿`, `${fmt(gifts.chicken_total)}个鸡腿`,
          `直播里${fmt(gifts.live_chicken)}个，房间里${fmt(gifts.room_chicken)}个。`
            + (previous ? `${yoy(gifts.chicken_total, previous, ly)}（${ly}年同期${fmt(previous)}个）。` : ""));
        if (gifts.chicken_fans.length) yy = rankBars(q, yy + 24, "送鸡腿最多的粉丝", gifts.chicken_fans.map((fan) => ({ label: fan.name, value: fan.count, caption: `${fmt(fan.count)}鸡腿` })), false);
        return yy;
      });
    }
    if (gifts.score_total) {
      section(false, (q, sy, label) => {
        const previous = (last.gifts || {}).score_total;
        let yy = chapter(q, sy, false, label, "ELECTION", `${name}收到的总选积分`, `${fmt(gifts.score_total)}分`,
          `直播里${fmt(gifts.live_score)}分，房间里${fmt(gifts.room_score)}分。总选积分礼物单独计算，不算进鸡腿。`
            + `直播回放从${gifts.gifts_listed_since ? chinaDate(gifts.gifts_listed_since) : "2026年5月"}起才记录礼物，所以直播积分只算这之后的，积分不做同比。`);
        if (gifts.score_fans.length) yy = rankBars(q, yy + 24, "送积分最多的粉丝", gifts.score_fans.map((fan) => ({ label: fan.name, value: fan.count, caption: `${fmt(fan.count)}分` })), false);
        return yy;
      });
    }
    const overlap = report.fan_overlap || {};
    const overlapParts = [["activity", "按发言"], ["points", "按总选积分"]].filter(([key]) => overlap[key] && overlap[key].fans);
    if (overlapParts.length) {
      section(false, (q, sy, label) => {
        const main = overlap[overlapParts[0][0]];
        let yy = chapter(q, sy, false, label, "FAN OVERLAP", `${name}的粉丝还推谁？`,
          `${Math.round(100 * main.only_her / main.fans)}%的粉丝只推${name}`,
          `按账号算，改过名的算一个人。按发言：在一位成员的5场以上直播发了30句以上弹幕，或在她房间留言30条以上，并且占TA所有发言的5%以上，算推她。`
            + `按总选积分：给她送了1分以上，并且占TA全部积分的5%以上。直播间的积分只算${report.year}年5月以后的，之前的回放不记录礼物。`
            + `下面是她的粉丝里，同时也推这些成员的比例。`);
        for (const [key, title] of overlapParts) {
          const part = overlap[key];
          yy = rankBars(q, yy + 24, `${title}：${fmt(part.fans)}位粉丝，${Math.round(100 * part.only_her / part.fans)}%只推她`,
            part.shared.map((member) => ({ label: member.name, value: member.fans,
                                           caption: `${Math.round(100 * member.fans / part.fans)}% · ${fmt(member.fans)}人` })), false);
        }
        return yy;
      });
    }
    if (report.partners.length) {
      section(true, (q, sy, label) => {
        const yy = chapter(q, sy, true, label, "PARTNERS", `和${name}互动最多的成员`, "", "");
        return partnerSection(q, yy, report);
      });
    }
    if (report.intimacy && report.intimacy.length) {
      section(true, (q, sy, label) => {
        let yy = chapter(q, sy, true, label, "INTIMACY", `${name}的亲密度排名`, `第一名：${report.intimacy[0].name}`,
          `只看次数，爱串门的成员会排在每个人的榜首。亲密度看的是：TA和所有成员的互动里，有百分之多少是和${name}的。`
            + "互动指互相去对方房间留言、去对方直播发弹幕，次数太少的不参与排名。");
        yy = intimacySection(q, yy, report);
        const teams = report.team_intimacy || [];
        if (!teams.length) return yy;
        text(q, "和哪个队最亲？", PAD, yy + 8, 36, C.light);
        yy = para(q, `同样的算法换成队伍：这个队的成员和所有人的互动里，有百分之多少是和${name}的。`, PAD, yy + 60, CW, 18, C.lightMuted, 27);
        return rankBars(q, yy + 20, "", teams.map((team) => ({
          label: `${team.group_name} ${team.team_name}`.trim() + (team.own ? "（自己队）" : ""),
          value: team.share, caption: `${team.share.toFixed(1)}% · 互动${fmt(team.count)}次`
        })), true);
      });
    }
    if (dark === false) y = divider(p, y, C.cream, C.navy);
    return memberFooter(p, y, report);
  };

  const loadFont = async () => {
    if (document.fonts && [...document.fonts].some((face) => face.family === FONT && face.status === "loaded")) return;
    const face = new FontFace(FONT, `url(${document.querySelector("script[src*='report.js']").src.replace(/report\.js.*$/, "fusion-pixel-zh_hans.woff2")})`);
    await face.load();
    document.fonts.add(face);
  };

  const loadImage = (src) => new Promise((resolve) => {
    if (!src) { resolve(null); return; }
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => resolve(null);
    image.src = src;
  });

  // Other poster kinds (the flip report) register here from their own script.
  const extraLayouts = {};
  const registerLayout = (kind, layout) => { extraLayouts[kind] = layout; };

  const renderPoster = async (canvas, report, options = {}) => {
    await loadFont();
    const extra = extraLayouts[report.kind];
    const images = extra ? await extra.images(report, loadImage) : {
      fan: await loadImage(report.fan_avatar), member: await loadImage(report.member_avatar),
      // Partner avatars are the shared thumbnails, not copies inside every report: embedding
      // them tripled the report's size and the server's uplink is small.
      partners: await Promise.all((report.intimacy || []).map((partner) => loadImage(
        partner.avatar || (partner.member_pocket_id ? `/api/member-reports/${partner.member_pocket_id}/avatar` : null))))
    };
    const interactive = Boolean(options.interactive);
    const measureCanvas = document.createElement("canvas");
    const draw = extra ? extra.draw : report.kind === "member" ? memberLayout : layout;
    const height = Math.ceil(draw({ ctx: measureCanvas.getContext("2d"), draw: false, images, interactive }, report));
    const scale = Math.min(SCALE, Math.sqrt(MAX_CANVAS_AREA / (W * height)), MAX_CANVAS_SIDE / height);
    canvas.width = Math.floor(W * scale);
    canvas.height = Math.floor(height * scale);
    const ctx = canvas.getContext("2d");
    ctx.imageSmoothingEnabled = false;
    ctx.scale(scale, scale);
    const hotspots = [];
    draw({ ctx, draw: true, images, interactive, hotspots }, report);
    return { height, hotspots };
  };

  // In-app browsers (WeChat, QQ, Weibo…) and some mobile browsers ignore
  // <a download>, so mobile users get the share sheet or a long-press image.
  const IN_APP_BROWSER = /MicroMessenger|QQ\/|MQQBrowser|Weibo|DingTalk|AlipayClient|XiaoHongShu|aweme|Douyin|Bytedance/i;
  const MOBILE = /Android|iPhone|iPad|iPod|Mobile/i;

  const showLongPressImage = (dataUrl) => {
    const overlay = document.createElement("div");
    overlay.className = "report-save-overlay";
    const bar = document.createElement("div");
    bar.className = "report-save-bar";
    const hint = document.createElement("span");
    hint.textContent = "长按图片，选择「保存图片」";
    const close = document.createElement("button");
    close.type = "button";
    close.textContent = "关闭";
    close.addEventListener("click", () => overlay.remove());
    bar.append(hint, close);
    const image = document.createElement("img");
    image.src = dataUrl;
    image.alt = "口袋48年度报告海报";
    overlay.append(bar, image);
    document.body.append(overlay);
  };

  // The exported PNG never contains the "download" button.
  const downloadPoster = async (report) => {
    const exportCanvas = document.createElement("canvas");
    await renderPoster(exportCanvas, report);
    const fileName = extraLayouts[report.kind] ? extraLayouts[report.kind].fileName(report)
      : report.kind === "member"
      ? `口袋48成员年报-${report.member_name}-${report.year}.png`
      : `口袋48年度报告-${report.display_name || "我"}-${report.member_name}.png`;
    const agent = navigator.userAgent || "";
    if (MOBILE.test(agent) || IN_APP_BROWSER.test(agent)) {
      const blob = await new Promise((resolve) => exportCanvas.toBlob(resolve, "image/png"));
      const file = blob && new File([blob], fileName, { type: "image/png" });
      if (file && !IN_APP_BROWSER.test(agent) && navigator.canShare && navigator.canShare({ files: [file] })) {
        try {
          await navigator.share({ files: [file], title: "口袋48年度报告" });
          return;
        } catch (error) {
          if (error && error.name === "AbortError") return;
        }
      }
      showLongPressImage(exportCanvas.toDataURL("image/png"));
      return;
    }
    exportCanvas.toBlob((blob) => {
      const link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = fileName;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 10000);
    }, "image/png");
  };

  const addHotspots = (wrap, hotspots, height, report) => {
    wrap.querySelectorAll(".report-hotspot").forEach((element) => element.remove());
    hotspots.forEach((spot) => {
      const element = document.createElement(spot.action === "create" ? "a" : "button");
      element.className = "report-hotspot";
      if (spot.action === "create") {
        element.href = "/report";
        element.setAttribute("aria-label", "生成你的口袋48年度报告");
      } else {
        element.type = "button";
        element.setAttribute("aria-label", "下载这张海报");
        element.addEventListener("click", () => downloadPoster(report));
      }
      Object.assign(element.style, {
        left: `${spot.x / W * 100}%`, top: `${spot.y / height * 100}%`,
        width: `${spot.w / W * 100}%`, height: `${spot.h / height * 100}%`
      });
      wrap.append(element);
    });
  };

  // ---------- page wiring ----------
  const statusBox = document.querySelector("#report-status");
  const output = document.querySelector("#report-output");
  const canvas = document.querySelector("#report-canvas");
  const form = document.querySelector("#report-form");
  const submit = document.querySelector("#report-submit");
  let currentJob = null;
  let currentReport = null;
  let copyLinkUrl = "";

  const showLinkBox = (jobId) => {
    let box = document.querySelector("#report-link-box");
    if (!box) {
      box = document.createElement("div");
      box.id = "report-link-box";
      box.className = "report-link-box";
      statusBox.after(box);
    }
    box.replaceChildren();
    const caption = document.createElement("span");
    caption.textContent = "你的专属链接（7 天内有效，只有拿到链接的人能看）：";
    const link = document.createElement("a");
    link.href = `/report?job=${jobId}`;
    link.textContent = shareUrl(jobId);
    const copy = document.createElement("button");
    copy.type = "button";
    copy.className = "secondary-button";
    copy.textContent = "复制";
    copy.addEventListener("click", async () => {
      try { await navigator.clipboard.writeText(shareUrl(jobId)); copy.textContent = "已复制"; } catch { copy.textContent = "请手动复制"; }
    });
    box.append(caption, link, copy);
  };

  const showStatus = (message, isError = false) => {
    statusBox.hidden = false;
    statusBox.textContent = message;
    statusBox.classList.toggle("is-error", isError);
  };

  const errorMessage = (body, fallback) => (body && body.error && body.error.message) || (body && body.detail ? "输入有误，请检查 UID 和昵称" : fallback);

  // Recent reports live only in this browser; the random job link is the key.
  const HISTORY_KEY = "p48-report-jobs";
  const HISTORY_DAYS = 7;
  const readHistory = () => {
    try {
      const cutoff = Date.now() - HISTORY_DAYS * 86400000;
      return JSON.parse(window.localStorage.getItem(HISTORY_KEY) || "[]").filter((item) => item.created > cutoff);
    } catch {
      return [];
    }
  };
  const writeHistory = (items) => {
    try { window.localStorage.setItem(HISTORY_KEY, JSON.stringify(items.slice(0, 10))); } catch { /* storage may be disabled */ }
  };
  const rememberJob = (job) => writeHistory([
    { id: job.id, member: job.member_name, scope: job.scope, created: Date.now() },
    ...readHistory().filter((item) => item.id !== job.id)
  ]);
  const shareUrl = (jobId) => `${window.location.origin}/report?job=${jobId}`;

  const showHistory = async () => {
    const box = document.querySelector("#report-history");
    const list = document.querySelector("#report-history-list");
    if (!box || !list) return;
    const items = readHistory();
    const kept = [];
    list.replaceChildren();
    for (const item of items) {
      let label = "";
      try {
        const response = await fetch(`/api/reports/${item.id}`, { headers: { Accept: "application/json" } });
        if (response.status === 404) continue;
        const job = await response.json();
        label = { completed: "已完成", failed: "生成失败", queued: "排队中", running: "生成中" }[job.status] || "";
      } catch {
        label = "";
      }
      kept.push(item);
      const row = document.createElement("li");
      const link = document.createElement("a");
      link.href = `/report?job=${item.id}`;
      link.textContent = `${item.member} · ${item.scope === "2026" ? "2026" : "2025—2026"}`;
      const meta = document.createElement("small");
      meta.textContent = ` ${new Date(item.created).toLocaleString("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" })}${label ? ` · ${label}` : ""}`;
      row.append(link, meta);
      list.append(row);
    }
    writeHistory(kept);
    box.hidden = kept.length === 0;
  };

  const describe = (job) => {
    const later = "可以先关掉页面，7 天内打开这个链接就能看到结果。";
    if (job.status === "queued") return `排队中，前面还有${Math.max(0, job.queue_position - 1)}位。${later}`;
    if (job.status === "running") return `${job.progress}……第一次查询某位成员需要下载回放弹幕，可能要一两分钟。${later}`;
    return job.progress;
  };

  const poll = async (jobId) => {
    currentJob = jobId;
    for (;;) {
      if (currentJob !== jobId) return;
      let job;
      try {
        const response = await fetch(`/api/reports/${jobId}`, { headers: { Accept: "application/json" } });
        job = await response.json();
        if (!response.ok) { showStatus(errorMessage(job, "报告不存在或已过期"), true); if (submit) submit.disabled = false; return; }
      } catch {
        showStatus("网络有点问题，正在重试……", true);
        await new Promise((resolve) => setTimeout(resolve, 4000));
        continue;
      }
      if (job.status === "completed") {
        showStatus("生成好了！可以下载 PNG，或者复制链接分享（7 天内有效）。");
        if (statusBox.dataset.share) statusBox.hidden = true;
        currentReport = job.result;
        output.hidden = false;
        const shareWrap = document.querySelector("#report-poster-wrap");
        const rendered = await renderPoster(canvas, job.result, { interactive: Boolean(shareWrap) });
        if (shareWrap) addHotspots(shareWrap, rendered.hotspots, rendered.height, job.result);
        if (submit) submit.disabled = false;
        return;
      }
      if (job.status === "failed") {
        const advanced = document.querySelector(".report-advanced");
        if (job.error && job.error.code === "report_user_not_found" && advanced) {
          // Fans who only chat in lives never appear in the room archive, so
          // their nicknames have to be typed in before danmaku can be matched.
          showStatus("公开存档里没有这个 UID 的房间留言，所以认不出你在直播间用的昵称。请在下面「补充用过的昵称」里填上你在直播间的昵称（每行一个），再点生成。", true);
          advanced.open = true;
          document.querySelector("#report-nicknames")?.focus();
        } else {
          showStatus(job.error ? job.error.message : "生成失败，请稍后再试", true);
        }
        if (submit) submit.disabled = false;
        return;
      }
      showStatus(describe(job));
      await new Promise((resolve) => setTimeout(resolve, 2500));
    }
  };

  form?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const uid = form.querySelector("#report-uid").value.trim();
    if (!form.querySelector("#report-member").value) { showStatus("请先选一位成员。", true); return; }
    if (!/^[0-9]{1,12}$/.test(uid)) { showStatus("UID 应该是 1 到 12 位数字。", true); return; }
    const nicknames = form.querySelector("#report-nicknames").value.split("\n").map((line) => line.trim()).filter(Boolean).slice(0, 5);
    submit.disabled = true;
    output.hidden = true;
    showStatus("正在提交……");
    try {
      const response = await fetch("/api/reports", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
          "X-CSRF-Token": document.querySelector('meta[name="csrf-token"]')?.content || ""
        },
        body: JSON.stringify({
          uid,
          member_pocket_id: form.querySelector("#report-member").value,
          scope: form.querySelector("input[name='scope']:checked").value,
          extra_nicknames: nicknames
        })
      });
      const job = await response.json();
      if (!response.ok) { showStatus(errorMessage(job, "提交失败，请检查输入"), true); submit.disabled = false; return; }
      history.replaceState(null, "", `/report?job=${job.id}`);
      copyLinkUrl = shareUrl(job.id);
      rememberJob(job);
      showLinkBox(job.id);
      poll(job.id);
    } catch {
      showStatus("提交失败，请稍后再试", true);
      submit.disabled = false;
    }
  });

  document.querySelector("#report-download")?.addEventListener("click", () => {
    if (currentReport) downloadPoster(currentReport);
  });

  document.querySelector("#report-copy-link")?.addEventListener("click", async () => {
    const url = copyLinkUrl || window.location.href;
    try {
      await navigator.clipboard.writeText(url);
      showStatus("链接已复制，7 天内有效。打开后只显示这张海报。");
    } catch {
      showStatus(url);
    }
  });

  const sample = document.querySelector("#report-sample");
  let sampleRendered = false;
  sample?.addEventListener("toggle", async () => {
    if (!sample.open || sampleRendered) return;
    sampleRendered = true;
    try {
      const response = await fetch(sample.dataset.sampleUrl, { headers: { Accept: "application/json" } });
      await renderPoster(document.querySelector("#report-sample-canvas"), await response.json());
    } catch {
      sampleRendered = false;
    }
  });

  // Rebuild the option list instead of hiding options: Safari ignores hidden <option>s.
  const memberSearch = document.querySelector("#report-member-search");
  const memberSelect = document.querySelector("#report-member");
  if (memberSearch && memberSelect) {
    const allMembers = Array.from(memberSelect.options).map((option) => ({
      value: option.value, label: option.textContent.trim(), search: option.dataset.search || ""
    }));
    memberSearch.addEventListener("input", () => {
      const terms = memberSearch.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
      const previous = memberSelect.value;
      const matches = allMembers.filter((member) => terms.every((term) => member.search.includes(term)));
      memberSelect.replaceChildren(...matches.map((member) => new Option(member.label, member.value)));
      if (!matches.length) {
        const empty = new Option("没有找到这位成员", "");
        empty.disabled = true;
        memberSelect.append(empty);
      }
      memberSelect.value = matches.some((member) => member.value === previous) ? previous : (matches[0] || { value: "" }).value;
    });
  }

  showHistory();

  const memberPage = document.querySelector("#member-report");
  if (memberPage) {
    const showMemberReport = async (attempt = 1) => {
      if (attempt === 1) showStatus("正在读取报告……");
      try {
        const response = await fetch(`/api/member-reports/${memberPage.dataset.memberId}`, { headers: { Accept: "application/json" } });
        // 503 means the server is at its connection limit: wait in line instead of failing.
        if (response.status === 503 && attempt < 30) {
          showStatus("现在访问的人比较多，正在排队，马上就好……");
          setTimeout(() => showMemberReport(attempt + 1), 2000);
          return;
        }
        const report = await response.json();
        if (!response.ok) { showStatus(errorMessage(report, "这位成员的年报还没有生成"), true); return; }
        currentReport = report;
        output.hidden = false;
        await renderPoster(canvas, report);
        statusBox.hidden = true;
      } catch {
        showStatus("读取失败，请稍后再试", true);
      }
    };
    showMemberReport();
  }

  const memberReportSearch = document.querySelector("#member-report-search");
  if (memberReportSearch) {
    const memberCards = Array.from(document.querySelectorAll(".member-card"));
    const firstMatch = () => memberCards.find((card) => !card.hidden);
    memberReportSearch.addEventListener("input", () => {
      const terms = memberReportSearch.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
      memberCards.forEach((card) => { card.hidden = !terms.every((term) => card.dataset.search.includes(term)); });
      document.querySelectorAll(".member-team, .member-group").forEach((block) => {
        block.hidden = !block.querySelector(".member-card:not([hidden])");
      });
      document.querySelector("#member-report-empty").hidden = Boolean(firstMatch());
    });
    memberReportSearch.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && firstMatch()) window.location.href = firstMatch().href;
    });
  }

  const initialJob = new URLSearchParams(window.location.search).get("job");
  if (statusBox && initialJob && /^[0-9a-f]{32}$/.test(initialJob)) {
    if (submit) submit.disabled = true;
    showStatus("正在读取报告……");
    poll(initialJob);
  }

  window.P48Report = {
    renderPoster, downloadPoster, registerLayout,
    kit: { W, PAD, CW, measure, rect, text, wrap, para, frame, background, divider, fmt, seeded }
  };
})();
