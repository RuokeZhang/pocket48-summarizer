(() => {
  "use strict";

  const { renderPoster, downloadPoster, registerLayout, kit } = window.P48Report;
  const { W, PAD, CW, measure, rect, text, wrap, para, frame, background, divider, fmt, seeded } = kit;

  // Three colour sets to choose from; ?palette=sea or ?palette=sunset previews the others.
  const PALETTES = {
    berry: {
      dark: "#2A1B3D", panel: "#3B2856", line: "#5B4180",
      paper: "#FFF5E8", paperPanel: "#F7E4D0", paperLine: "#E6C9AE",
      ink: "#2A1B3D", inkMuted: "#6B5A78", light: "#FFF5E8", lightMuted: "#C3B4D6",
      coral: "#FF8577", accent: "#D9534F", mint: "#7FD8BE", gold: "#FFCF6B", gray: "#B9AFC4",
      sky: ["#1D1230", "#2A1B3D", "#3B2556", "#583171", "#8A4A86", "#C96E8E"],
      hillFar: "#4A2D63", hillNear: "#36224C", mailbox: "#3FA47A", mailboxLight: "#6FD3A3", mailboxDark: "#246B4E",
      years: ["#E8A33D", "#3FB8A4", "#9B6BD6", "#FF8577"]
    },
    sea: {
      dark: "#14303A", panel: "#1E4350", line: "#2F6070",
      paper: "#FDF6EC", paperPanel: "#F3E5D3", paperLine: "#DDC8AE",
      ink: "#14303A", inkMuted: "#566E75", light: "#FDF6EC", lightMuted: "#A9C4C8",
      coral: "#FF9E7A", accent: "#E2694A", mint: "#9BE3D0", gold: "#F7D06B", gray: "#A7B6B9",
      sky: ["#0C1F27", "#14303A", "#1C4450", "#2A5E66", "#4E8580", "#E3A47F"],
      hillFar: "#21505A", hillNear: "#173C45", mailbox: "#3FA47A", mailboxLight: "#7ADDB0", mailboxDark: "#1F6247",
      years: ["#F2B84B", "#5CC8B8", "#8FA3F0", "#FF9E7A"]
    },
    sunset: {
      dark: "#3A1F2B", panel: "#4E2C3B", line: "#6E4256",
      paper: "#FFF3EC", paperPanel: "#F8E0D6", paperLine: "#E8C3B4",
      ink: "#3A1F2B", inkMuted: "#7A5A63", light: "#FFF3EC", lightMuted: "#D7B9C3",
      coral: "#FF8FA3", accent: "#D6456B", mint: "#B5A8F0", gold: "#FFD27A", gray: "#C9B3BA",
      sky: ["#24121B", "#3A1F2B", "#5A2C3E", "#8A3F50", "#C8615E", "#F2A06E"],
      hillFar: "#5B3042", hillNear: "#432532", mailbox: "#3FA47A", mailboxLight: "#72D6A6", mailboxDark: "#246B4E",
      years: ["#F2B84B", "#6BC7A8", "#B5A8F0", "#FF8FA3"]
    }
  };
  const C = PALETTES[new URLSearchParams(window.location.search).get("palette")] || PALETTES.berry;
  const TYPE_COLOR = { t: C.coral, a: C.mint, v: C.gold, r: C.gray, w: null };
  const TYPE_LABEL = { text: "文字", audio: "语音", video: "视频" };

  const duration = (minutes) => {
    if (minutes === null || minutes === undefined) return "—";
    if (minutes < 1) return "不到1分钟";
    if (minutes < 60) return `${Math.round(minutes)}分钟`;
    if (minutes < 1440) return `${Math.round(minutes / 60)}小时`;
    return `${Math.round(minutes / 1440)}天`;
  };
  const clip = (p, value, width, size, maxLines) => {
    const lines = wrap(p, value, width, size);
    if (lines.length <= maxLines) return lines;
    const kept = lines.slice(0, maxLines);
    let last = kept[maxLines - 1];
    while (last && measure(p, `${last}……`, size) > width) last = last.slice(0, -1);
    kept[maxLines - 1] = `${last}……`;
    return kept;
  };
  const drawLines = (p, lines, x, y, size, color, lineHeight = size * 1.5, align = "left") => {
    lines.forEach((line, index) => text(p, line, x, y + index * lineHeight, size, color, align));
    return y + lines.length * lineHeight;
  };
  const drawImage = (p, image, x, y, size) => {
    if (!p.draw || !image) return;
    p.ctx.imageSmoothingEnabled = true;
    p.ctx.imageSmoothingQuality = "high";
    p.ctx.drawImage(image, x, y, size, size);
    p.ctx.imageSmoothingEnabled = false;
  };

  // A postage stamp: paper with bitten-out perforations around the picture.
  const stamp = (p, image, x, y, size, edge, paper, behind) => {
    const margin = Math.max(8, Math.round(size / 12 / 4) * 4);
    const outer = size + margin * 2;
    rect(p, x - margin, y - margin, outer, outer, paper);
    const hole = Math.max(4, Math.round(margin / 2 / 4) * 4);
    const step = hole * 2;
    for (let offset = hole / 2; offset < outer - hole; offset += step) {
      rect(p, x - margin + offset, y - margin - hole / 2, hole, hole, behind);
      rect(p, x - margin + offset, y + size + margin - hole / 2, hole, hole, behind);
      rect(p, x - margin - hole / 2, y - margin + offset, hole, hole, behind);
      rect(p, x + size + margin - hole / 2, y - margin + offset, hole, hole, behind);
    }
    rect(p, x - 4, y - 4, size + 8, size + 8, edge);
    rect(p, x, y, size, size, C.panel);
    if (image) {
      drawImage(p, image, x, y, size);
    } else {
      const unit = size / 16;
      rect(p, x + 6 * unit, y + 3 * unit, 4 * unit, 4 * unit, C.lightMuted);
      rect(p, x + 5 * unit, y + 4 * unit, 6 * unit, 2 * unit, C.lightMuted);
      rect(p, x + 4 * unit, y + 8 * unit, 8 * unit, unit, C.lightMuted);
      rect(p, x + 3 * unit, y + 9 * unit, 10 * unit, 5 * unit, C.lightMuted);
    }
    return outer;
  };

  // ---------- header: a night street with a mailbox and falling letters ----------
  const ENVELOPE = ["ooooooooo", "odwwwwwdo", "owdwwwdwo", "owwdhdwwo", "owwwwwwwo", "ooooooooo"];
  const scene = (p, y) => {
    const gw = 180, gh = 60, unit = 4;
    if (!p.draw) return y + gh * unit;
    const grid = Array.from({ length: gh }, () => new Array(gw).fill(null));
    const fill = (x0, y0, x1, y1, color) => {
      for (let yy = Math.max(0, y0); yy < Math.min(gh, y1); yy += 1)
        for (let xx = Math.max(0, x0); xx < Math.min(gw, x1); xx += 1) grid[yy][xx] = color;
    };
    const sprite = (rows, colors, x0, y0) => rows.forEach((row, ry) => Array.from(row).forEach((char, rx) => {
      if (char !== "." && y0 + ry < gh && x0 + rx < gw && y0 + ry >= 0) grid[y0 + ry][x0 + rx] = colors[char];
    }));
    [[0, 10], [10, 20], [20, 28], [28, 36], [36, 42], [42, 60]].forEach(([top, bottom], index) => fill(0, top, gw, bottom, C.sky[index]));
    const random = seeded(17);
    for (let index = 0; index < 40; index += 1) {
      const sx = Math.floor(random() * gw), sy = Math.floor(random() * 30);
      grid[sy][sx] = random() < 0.6 ? C.light : C.lightMuted;
    }
    for (let yy = 4; yy <= 14; yy += 1)
      for (let xx = 22; xx <= 32; xx += 1) {
        if ((xx - 27) ** 2 + (yy - 9) ** 2 <= 26) grid[yy][xx] = C.gold;
        if ((xx - 30) ** 2 + (yy - 7) ** 2 <= 18) grid[yy][xx] = C.sky[0];
      }
    for (let xx = 0; xx < gw; xx += 1) fill(xx, Math.floor(42 - 5 * Math.sin(xx / 14 + 1) - 3 * Math.sin(xx / 6.1)), xx + 1, gh, C.hillFar);
    for (let xx = 0; xx < gw; xx += 1) fill(xx, Math.floor(49 - 3 * Math.sin(xx / 10 + 2) - 2 * Math.sin(xx / 4.3)), xx + 1, gh, C.hillNear);
    fill(0, 54, gw, gh, C.panel);
    for (let xx = 0; xx < gw; xx += 6) fill(xx, 54, xx + 3, 55, C.line);
    // The green Chinese post box.
    const mx = 134;
    fill(mx + 3, 18, mx + 17, 19, C.mailboxDark);
    fill(mx + 1, 19, mx + 19, 21, C.mailbox);
    fill(mx, 21, mx + 20, 50, C.mailbox);
    fill(mx, 21, mx + 2, 50, C.mailboxLight);
    fill(mx + 18, 21, mx + 20, 50, C.mailboxDark);
    fill(mx - 1, 24, mx + 21, 26, C.mailboxDark);
    fill(mx + 4, 29, mx + 16, 31, "#1A1424");
    fill(mx + 5, 34, mx + 15, 42, C.gold);
    fill(mx + 7, 36, mx + 13, 37, C.accent);
    fill(mx + 7, 39, mx + 13, 40, C.accent);
    fill(mx + 7, 50, mx + 13, 56, C.mailboxDark);
    const colors = { o: "#1A1424", w: C.light, d: C.lightMuted, h: C.accent };
    [[96, 6], [112, 18], [70, 14], [118, 2], [86, 28], [52, 24], [160, 8]].forEach(([ex, ey]) => sprite(ENVELOPE, colors, ex, ey));
    // A letter halfway into the slot.
    fill(mx + 6, 26, mx + 14, 29, C.light);
    fill(mx + 9, 27, mx + 11, 28, C.accent);
    grid.forEach((row, ry) => {
      let start = 0;
      for (let column = 1; column <= gw; column += 1) {
        if (column === gw || row[column] !== row[start]) {
          if (row[start]) rect(p, start * unit, y + ry * unit, (column - start) * unit, unit, row[start]);
          start = column;
        }
      }
    });
    return y + gh * unit;
  };

  const header = (p, y, report) => {
    const t = report.totals;
    background(p, y, 72, C.dark);
    text(p, "POCKET48 · 翻牌年报", PAD, y + 24, 24, C.lightMuted);
    if (report.first_asked) text(p, `${report.first_asked.slice(0, 4)}—${report.last_asked.slice(0, 4)}`, W - PAD, y + 24, 24, C.lightMuted, "right");
    y = scene(p, y + 72);
    const name = report.display_name || "你";
    let size = 48;
    while (size > 24 && measure(p, name, size) > CW) size -= 12;
    const nameLines = wrap(p, name, CW, size);
    const avatarSize = 128;
    const height = 112 + 32 + nameLines.length * size * 1.25 + 12 + 48 + 40 + 40;
    background(p, y, height, C.dark);
    stamp(p, p.images && p.images.fan, Math.round(W / 2 - avatarSize / 2), y - 48, avatarSize, C.light, C.paper, C.dark);
    let cursor = y + 112 + 32;
    nameLines.forEach((line) => { text(p, line, W / 2, cursor, size, C.light, "center"); cursor += size * 1.25; });
    text(p, `${fmt(t.asked)}张翻牌，寄给${t.members}位成员`, W / 2, cursor + 12, 36, C.coral, "center");
    if (report.first_asked) text(p, `${report.first_asked} — ${report.last_asked}`, W / 2, cursor + 64, 24, C.lightMuted, "center");
    return y + height;
  };

  const tiles = (p, y, report) => {
    const t = report.totals;
    const rate = t.asked ? Math.round(t.answered / t.asked * 100) : 0;
    return tileGrid(p, y, [
      [fmt(t.asked), "张翻牌", C.coral],
      [`${rate}%`, `被翻了（${fmt(t.answered)}张）`, C.mint],
      [fmt(t.cost), "个鸡腿", C.gold],
      [`${t.members}`, "位成员", null]
    ]);
  };

  const tileGrid = (p, y, items) => {
    const height = 2 * 120 + 28 + 56;
    background(p, y, height, C.dark);
    const tileWidth = (W - 72 - 28) / 2;
    items.forEach(([value, label, chip], index) => {
      const x = 36 + (index % 2) * (tileWidth + 28), ty = y + 20 + Math.floor(index / 2) * 148;
      frame(p, x, ty, tileWidth, 120, C.panel, C.line);
      let vx = x + 20;
      if (chip) { rect(p, vx, ty + 32, 20, 20, chip); vx += 34; }
      let size = 60;
      while (size > 36 && measure(p, value, size) > tileWidth - (vx - x) - 20) size -= 12;
      text(p, value, vx, ty + 12 + (60 - size) / 2, size, C.light);
      wrap(p, label, tileWidth - 40, 24).slice(0, 1).forEach((line) => text(p, line, x + 20, ty + 80, 24, C.lightMuted));
    });
    return y + height;
  };

  const chapter = (p, y, dark, tag, english, title, lead, sub) => {
    const ink = dark ? C.light : C.ink, muted = dark ? C.lightMuted : C.inkMuted;
    y += 12;
    const tagWidth = measure(p, tag, 24) + 24;
    rect(p, PAD, y, tagWidth, 36, dark ? C.coral : C.ink);
    text(p, tag, PAD + 12, y + 6, 24, dark ? C.dark : C.light);
    text(p, english, W - PAD, y + 6, 24, muted, "right");
    y += 52;
    y = para(p, title, PAD, y, CW, 48, ink, 60);
    if (lead) y = para(p, lead, PAD, y + 12, CW, 36, dark ? C.coral : C.accent, 48);
    if (sub) y = para(p, sub, PAD, y + 8, CW, 24, muted, 36);
    return y;
  };

  // ---------- CH.1 every flip is a stamp ----------
  const stampGrid = (p, y, report) => {
    const codes = Array.from(report.stamps || "");
    const cell = codes.length > 400 ? 16 : codes.length > 200 ? 20 : 28;
    const gap = cell >= 28 ? 6 : 4;
    const perRow = Math.floor((CW + gap) / (cell + gap));
    codes.forEach((code, index) => {
      const x = PAD + (index % perRow) * (cell + gap), sy = y + Math.floor(index / perRow) * (cell + gap);
      const color = TYPE_COLOR[code];
      if (color) {
        rect(p, x, sy, cell, cell, color);
        rect(p, x + 4, sy + 4, cell - 8, cell - 8, C.paper);
        rect(p, x + 8, sy + 8, cell - 16, cell - 16, color);
      } else {
        frame(p, x + 2, sy + 2, cell - 4, cell - 4, C.paper, C.inkMuted);
      }
    });
    y += Math.ceil(codes.length / perRow) * (cell + gap) + 16;
    let lx = PAD;
    [["t", "文字"], ["a", "语音"], ["v", "视频"], ["r", "退回"], ["w", "还没翻"]].forEach(([code, label]) => {
      if (!codes.includes(code)) return;
      if (TYPE_COLOR[code]) rect(p, lx, y + 4, 20, 20, TYPE_COLOR[code]); else frame(p, lx + 2, y + 6, 16, 16, C.paper, C.inkMuted);
      text(p, label, lx + 28, y, 24, C.inkMuted);
      lx += 28 + measure(p, label, 24) + 28;
    });
    return y + 40;
  };

  const periodBars = (p, y, report) => {
    const periods = report.monthly || [];
    if (!periods.length) return y;
    const plot = 160;
    const slot = CW / periods.length;
    const barWidth = Math.max(4, Math.floor(Math.min(48, slot - 4) / 4) * 4);
    const maxAsked = Math.max(1, ...periods.map((period) => period.asked));
    const peakIndex = periods.findIndex((period) => period.asked === maxAsked);
    const baseline = y + 36 + plot;
    rect(p, PAD, baseline, CW, 4, C.paperLine);
    periods.forEach((period, index) => {
      const x = PAD + index * slot + (slot - barWidth) / 2;
      const height = period.asked ? Math.max(4, Math.round(period.asked / maxAsked * plot / 4) * 4) : 0;
      const answeredHeight = period.asked ? Math.round(period.answered / period.asked * height / 4) * 4 : 0;
      rect(p, x, baseline - height, barWidth, height, C.paperLine);
      rect(p, x, baseline - answeredHeight, barWidth, answeredHeight, C.coral);
      if (index === peakIndex) text(p, `${period.asked}`, x + barWidth / 2, baseline - height - 30, 24, C.accent, "center");
      const label = report.by_year ? period.period : `${Number(period.period.slice(5))}`;
      const labelEvery = Math.ceil(measure(p, report.by_year ? "2026" : "12", 24) / (slot - 2));
      if (index % labelEvery === 0) text(p, label, x + barWidth / 2, baseline + 12, 24, C.inkMuted, "center");
      if (!report.by_year && (index === 0 || period.period.endsWith("-01"))) text(p, period.period.slice(0, 4), PAD + index * slot, baseline + 44, 24, C.ink);
    });
    const legendY = baseline + (report.by_year ? 52 : 84);
    rect(p, PAD, legendY + 4, 20, 20, C.coral);
    text(p, "被翻", PAD + 28, legendY, 24, C.inkMuted);
    rect(p, PAD + 112, legendY + 4, 20, 20, C.paperLine);
    text(p, "没翻 / 退回", PAD + 140, legendY, 24, C.inkMuted);
    return legendY + 40;
  };

  // ---------- CH.2 members ----------
  const memberRows = (p, y, report) => {
    (report.members || []).forEach((member, index) => {
      const avatar = 72;
      const top = y + 20;
      stamp(p, p.images && p.images.members[index], PAD + 12, top + 12, avatar, C.line, C.paperPanel, C.dark);
      rect(p, PAD, top, 32, 32, index < 3 ? C.coral : C.line);
      text(p, `${index + 1}`, PAD + 16, top + 4, 24, index < 3 ? C.dark : C.light, "center");
      const tx = PAD + avatar + 48;
      const width = W - PAD - tx;
      text(p, member.name, tx, top, 36, C.light);
      const stats = [`翻了${member.asked}张`, `被翻${member.answered}张`, `${fmt(member.cost)}鸡腿`];
      if (member.median_wait_minutes !== null && member.median_wait_minutes !== undefined) stats.push(`一般等${duration(member.median_wait_minutes)}`);
      const statLines = [];
      stats.forEach((item) => {
        const last = statLines.length - 1;
        if (last >= 0 && measure(p, `${statLines[last]} · ${item}`, 24) <= width) statLines[last] += ` · ${item}`;
        else statLines.push(item);
      });
      let yy = drawLines(p, statLines, tx, top + 48, 24, C.lightMuted, 32);
      if (member.note) yy = para(p, member.note, tx, yy + 8, width, 24, C.coral, 36);
      y = Math.max(top + avatar + 24, yy);
    });
    return y + 12;
  };

  // ---------- CH.3 waiting for her reply ----------
  const waitCard = (p, y, label, flip, color) => {
    if (!flip) return y;
    const inner = CW - 40;
    const questionLines = clip(p, `“${flip.question}”`, inner, 24, 2);
    const height = 20 + 36 + 12 + questionLines.length * 36 + 20;
    frame(p, PAD + 4, y, CW - 8, height, C.paperPanel, C.paperLine);
    const labelWidth = measure(p, label, 24) + 20;
    rect(p, PAD + 20, y + 20, labelWidth, 36, color);
    text(p, label, PAD + 30, y + 26, 24, C.ink);
    text(p, `${flip.member} · 等了${duration(flip.wait_minutes)}`, PAD + 20 + labelWidth + 16, y + 26, 24, C.ink);
    drawLines(p, questionLines, PAD + 20, y + 68, 24, C.inkMuted, 36);
    return y + height + 20;
  };

  const hoursChart = (p, y, report) => {
    const hours = report.hours || [];
    const plot = 120;
    const maxCount = Math.max(1, ...hours);
    const slot = CW / 24;
    const barWidth = Math.floor((slot - 4) / 4) * 4;
    const baseline = y + 24 + plot;
    rect(p, PAD, baseline, CW, 4, C.paperLine);
    hours.forEach((count, hour) => {
      const height = count ? Math.max(4, Math.round(count / maxCount * plot / 4) * 4) : 0;
      rect(p, PAD + hour * slot + (slot - barWidth) / 2, baseline - height, barWidth, height, hour < 6 ? C.accent : C.coral);
      if (hour % 6 === 0) text(p, `${hour}点`, PAD + hour * slot, baseline + 12, 24, C.inkMuted);
    });
    return baseline + 48;
  };

  // ---------- CH.4 what she said to you ----------
  const quoteBlock = (p, y, quote) => {
    const bubbleWidth = 520;
    const questionLines = clip(p, quote.question, bubbleWidth - 40, 24, 2);
    const questionWidth = Math.min(bubbleWidth, Math.max(...questionLines.map((line) => measure(p, line, 24))) + 40);
    const qx = W - PAD - questionWidth;
    const questionHeight = questionLines.length * 36 + 24;
    rect(p, qx, y, questionWidth, questionHeight, C.line);
    drawLines(p, questionLines, qx + 20, y + 12, 24, C.lightMuted, 36);
    rect(p, W - PAD - 24, y + questionHeight, 12, 8, C.line);
    y += questionHeight + 28;
    const answerLines = wrap(p, quote.quote, bubbleWidth - 48, 36);
    const answerHeight = answerLines.length * 48 + 32;
    rect(p, PAD, y, bubbleWidth, answerHeight, C.paper);
    rect(p, PAD + 4, y + answerHeight, bubbleWidth - 8, 4, C.paperLine);
    rect(p, PAD + 24, y + answerHeight + 4, 12, 8, C.paper);
    drawLines(p, answerLines, PAD + 24, y + 16, 36, C.ink, 48);
    y += answerHeight + 16;
    const kind = TYPE_LABEL[quote.answer_type];
    text(p, `—— ${quote.member}${kind && kind !== "文字" ? `（${kind}回答）` : ""}`, PAD + 40, y, 24, C.coral);
    return y + 56;
  };

  // ---------- CH.5 the one to keep ----------
  const postcard = (p, y, flip, reason, image) => {
    const inner = CW - 48 - 112;
    const questionLines = clip(p, flip.question, CW - 48, 24, 4);
    const answerLines = clip(p, flip.answer || "（这条回答没有转出文字）", CW - 48, 24, 8);
    const top = y;
    let yy = top + 24;
    const headerLines = wrap(p, `${flip.member} · ${flip.asked_at}`, inner, 24);
    const headerHeight = Math.max(112, headerLines.length * 36 + 36 + 24);
    const height = 24 + headerHeight + 16 + 36 + questionLines.length * 36 + 28 + 36 + answerLines.length * 36 + 24;
    frame(p, PAD + 4, top, CW - 8, height, C.paperPanel, C.paperLine);
    stamp(p, image, W - PAD - 100, top + 28, 72, C.paperLine, C.paper, C.paperPanel);
    drawLines(p, headerLines, PAD + 24, yy, 24, C.inkMuted, 36);
    text(p, `${fmt(flip.cost)}鸡腿`, PAD + 24, yy + headerLines.length * 36 + 4, 24, C.accent);
    yy += headerHeight + 16;
    text(p, "你问", PAD + 24, yy, 24, C.accent);
    yy = drawLines(p, questionLines, PAD + 24, yy + 36, 24, C.ink, 36);
    for (let x = PAD + 24; x < W - PAD - 24; x += 16) rect(p, x, yy + 12, 8, 4, C.paperLine);
    yy += 28;
    text(p, "她答", PAD + 24, yy, 24, C.accent);
    drawLines(p, answerLines, PAD + 24, yy + 36, 24, C.ink, 36);
    y = top + height + 16;
    if (reason) y = para(p, reason, PAD, y + 8, CW, 24, C.inkMuted, 36);
    return y + 16;
  };

  const topicChips = (p, y, topics, fill = C.panel, border = C.coral, ink = C.light) => {
    let x = PAD;
    topics.forEach((topic) => {
      const width = measure(p, topic, 24) + 32;
      if (x + width > W - PAD) { x = PAD; y += 56; }
      frame(p, x + 4, y + 4, width - 8, 40, fill, border);
      text(p, topic, x + width / 2, y + 12, 24, ink, "center");
      x += width + 16;
    });
    return y + 64;
  };

  const footer = (p, y, notes, headline, subline = "") => {
    const lines = wrap(p, notes, CW, 24);
    const extra = p.interactive ? 84 : 0;
    const top = y;
    const height = 300 + extra + lines.length * 36 + 48 + (subline ? 44 : 0);
    background(p, top, height, C.dark);
    text(p, headline, W / 2, y + 40, 48, C.light, "center");
    if (subline) { text(p, subline, W / 2, y + 104, 24, C.lightMuted, "center"); y += 44; }
    const cta = "▶ 生成你的翻牌年报";
    const buttonWidth = Math.ceil(measure(p, cta, 36) + 64);
    const buttonX = Math.round((W - buttonWidth) / 2);
    frame(p, buttonX, y + 120, buttonWidth, 64, C.coral, C.light);
    text(p, cta, W / 2, y + 134, 36, C.dark, "center");
    if (p.draw && p.hotspots) p.hotspots.push({ action: "create", x: buttonX - 4, y: y + 116, w: buttonWidth + 8, h: 72 });
    text(p, "p48.ruokezhang.com/report/flips", W / 2, y + 208, 24, C.coral, "center");
    if (p.interactive) {
      const download = "⬇ 下载这张海报";
      const downloadWidth = Math.ceil(measure(p, download, 24) + 48);
      const downloadX = Math.round((W - downloadWidth) / 2);
      frame(p, downloadX, y + 256, downloadWidth, 48, C.panel, C.lightMuted);
      text(p, download, W / 2, y + 268, 24, C.light, "center");
      if (p.draw && p.hotspots) p.hotspots.push({ action: "download", x: downloadX - 4, y: y + 252, w: downloadWidth + 8, h: 56 });
    }
    rect(p, PAD, y + 268 + extra, CW, 2, C.line);
    lines.forEach((line, index) => text(p, line, PAD, y + 284 + extra + index * 36, 24, C.lightMuted));
    return top + height;
  };

  const flipLayout = (p, report) => {
    p.hangPunctuation = true;
    const t = report.totals;
    let y = header(p, 0, report);
    y = tiles(p, y, report);
    let dark = true;
    const section = (wantDark, render) => {
      if (dark !== wantDark) { y = divider(p, y, dark ? C.dark : C.paper, wantDark ? C.dark : C.paper); dark = wantDark; }
      const start = y;
      const end = render({ ...p, draw: false }, start) + 24;
      background(p, start, end - start, wantDark ? C.dark : C.paper);
      render(p, start);
      y = end;
    };
    // Each section renders twice (measure, then draw), so the number is taken outside it.
    let chapterNumber = 0;
    const nextTag = () => `CH.${++chapterNumber}`;

    const types = report.answer_types || {};
    const breakdown = [["文字", types.text], ["语音", types.audio], ["视频", types.video], ["退回", t.refunded], ["还没翻", t.waiting]]
      .filter(([, count]) => count).map(([label, count]) => `${label}${count}`).join(" · ");
    const peak = (report.monthly || []).reduce((best, period) => (period.asked > best.asked ? period : best), (report.monthly || [])[0]);
    const stampsTag = nextTag();
    section(false, (q, sy) => {
      let yy = chapter(q, sy, false, stampsTag, "STAMPS", "每一张翻牌，都是一枚邮票", breakdown,
        "按提问时间排，从左上角开始。");
      yy = stampGrid(q, yy + 24, report);
      if (peak && peak.asked) {
        const label = report.by_year ? `${peak.period}年` : `${peak.period.slice(0, 4)}年${Number(peak.period.slice(5))}月`;
        yy = para(q, `翻得最多的是${label}：${peak.asked}张`, PAD, yy + 16, CW, 36, C.accent, 48);
      }
      return periodBars(q, yy + 16, report);
    });

    if ((report.members || []).length) {
      const top = report.members[0];
      const membersTag = nextTag();
      section(true, (q, sy) => {
        const yy = chapter(q, sy, true, membersTag, "PEN PALS", "你最常写信给谁？", `${top.name}：${top.asked}张`,
          t.members > report.members.length ? `一共翻过${t.members}位成员，这里列出前${report.members.length}位。` : "");
        return memberRows(q, yy + 8, report);
      });
    }

    if (report.wait && report.wait.median_minutes !== null && report.wait.median_minutes !== undefined) {
      const hours = report.hours || [];
      let peakHour = 0;
      hours.forEach((count, hour) => { if (count > hours[peakHour]) peakHour = hour; });
      const waitTag = nextTag();
      section(false, (q, sy) => {
        let yy = chapter(q, sy, false, waitTag, "REPLY TIME", "等她回信要多久？", `一般等${duration(report.wait.median_minutes)}`,
          "从你提问到她回答，取所有被翻的翻牌的中位数。");
        yy = waitCard(q, yy + 24, "最快", report.wait.fastest, C.mint);
        if (report.wait.slowest && report.wait.slowest.id !== (report.wait.fastest || {}).id) yy = waitCard(q, yy, "最久", report.wait.slowest, C.gold);
        yy = para(q, `你最常在${peakHour}点提问${t.late_night ? `，有${t.late_night}张是凌晨0—6点写的` : ""}。`, PAD, yy + 8, CW, 24, C.inkMuted, 36);
        return hoursChart(q, yy + 16, report);
      });
    }

    if ((report.quotes || []).length) {
      const quotesTag = nextTag();
      section(true, (q, sy) => {
        let yy = chapter(q, sy, true, quotesTag, "REPLIES", "她对你说过的话", "", "从她的回答里摘出来的原话，语音和视频先转成了文字。");
        yy += 24;
        report.quotes.forEach((quote) => { yy = quoteBlock(q, yy, quote); });
        return yy;
      });
    }

    const keep = report.favorite || report.longest;
    if (keep) {
      const memberIndex = (report.members || []).findIndex((member) => member.name === keep.member);
      const keepTag = nextTag();
      section(false, (q, sy) => {
        const yy = chapter(q, sy, false, keepTag, "KEEPSAKE", "最想收藏的一张", "", report.favorite ? "" : "她回得最长的一张。");
        return postcard(q, yy + 24, keep, report.favorite ? report.favorite.reason : "", memberIndex >= 0 ? p.images.members[memberIndex] : null);
      });
    }

    if (report.overview || (report.topics || []).length) {
      const lastTag = nextTag();
      section(true, (q, sy) => {
        let yy = chapter(q, sy, true, lastTag, "P.S.", "写在最后", "", "");
        if (report.overview) yy = para(q, report.overview, PAD, yy + 16, CW, 36, C.light, 52);
        if ((report.topics || []).length) {
          yy = para(q, "你最常问的", PAD, yy + 24, CW, 24, C.lightMuted, 36);
          yy = topicChips(q, yy + 8, report.topics);
        }
        return yy;
      });
    }
    if (!dark) y = divider(p, y, C.paper, C.dark);
    return footer(p, y, "数据：登录后读取一次的口袋48翻牌记录，时间按北京时间，鸡腿不含退回的翻牌。语音和视频回答由 OpenAI 转成文字，总结和金句由大模型生成，可能有出入；金句都核对过出自回答原文。",
      "下一张，还等她回信");
  };

  registerLayout("flip", {
    images: async (report, loadImage) => ({
      fan: await loadImage(report.fan_avatar),
      members: await Promise.all((report.members || []).map((member) => loadImage(member.avatar)))
    }),
    draw: flipLayout,
    fileName: (report) => `口袋48翻牌年报-${report.display_name || "我"}.png`
  });

  // ---------- the one-member version: letters to her, year by year ----------
  const HEART = [".rr.rr.", "rrrrrrr", "rrrrrrr", ".rrrrr.", "..rrr..", "...r..."];
  const NUMERALS = ["零", "一", "两", "三", "四", "五", "六", "七", "八", "九", "十"];
  const clock = (seconds) => {
    const hours = Math.floor(seconds / 3600), minutes = Math.floor(seconds % 3600 / 60), rest = Math.round(seconds % 60);
    return `${hours}:${String(minutes).padStart(2, "0")}:${String(rest).padStart(2, "0")}`;
  };
  const minutesSeconds = (seconds) => `${Math.floor(seconds / 60)}′${String(Math.round(seconds % 60)).padStart(2, "0")}″`;
  const monthName = (label) => `${label.slice(0, 4)}年${Number(label.slice(5))}月`;
  const hoursLabel = (hours) => (hours < 1 ? `${Math.max(1, Math.round(hours * 60))}分钟` : `${hours}小时`);
  const shownYears = (report) => report.years.slice(-4);
  const monthRange = (row) => (row.last_month - row.first_month === 11 ? "全年"
    : row.first_month === row.last_month ? `${row.first_month}月` : `${row.first_month}—${row.last_month}月`);
  const yearColor = (report, year) => {
    const index = shownYears(report).findIndex((row) => row.year === year);
    return index >= 0 ? C.years[index] : C.gray;
  };

  const letterHeader = (p, y, report) => {
    background(p, y, 72, C.dark);
    text(p, "POCKET48 · 翻牌年报", PAD, y + 24, 24, C.lightMuted);
    if (report.first_asked) text(p, `${report.first_asked} — ${report.last_asked}`, W - PAD, y + 24, 24, C.lightMuted, "right");
    y = scene(p, y + 72);
    const size = 112;
    const combo = `${report.display_name || "你"} × ${report.member_name}`;
    let comboSize = 48;
    while (comboSize > 24 && measure(p, combo, comboSize) > CW) comboSize -= 12;
    const comboLines = wrap(p, combo, CW, comboSize);
    const yearCount = report.years.length;
    const subtitle = `${yearCount > 1 ? `${NUMERALS[yearCount] || yearCount}年` : ""}翻牌 · ${fmt(report.totals.asked)}封信`;
    const height = 96 + comboLines.length * comboSize * 1.25 + 16 + 48 + 32;
    background(p, y, height, C.dark);
    const top = y - 48;
    stamp(p, p.images && p.images.fan, Math.round(W / 2 - 140 - size / 2), top, size, C.light, C.paper, C.dark);
    stamp(p, p.images && p.images.member, Math.round(W / 2 + 140 - size / 2), top, size, C.light, C.paper, C.dark);
    HEART.forEach((row, ry) => Array.from(row).forEach((char, rx) => {
      if (char !== ".") rect(p, W / 2 - 21 + rx * 6, top + size / 2 - 18 + ry * 6, 6, 6, C.coral);
    }));
    let cursor = y + 96;
    comboLines.forEach((line) => { text(p, line, W / 2, cursor, comboSize, C.light, "center"); cursor += comboSize * 1.25; });
    text(p, subtitle, W / 2, cursor + 16, 36, C.coral, "center");
    return y + height;
  };

  const letterTiles = (p, y, report) => {
    const t = report.totals;
    return tileGrid(p, y, [
      [fmt(t.asked), "封翻牌，你写给她", C.coral],
      [fmt(t.answered), t.waiting ? `次回音 · ${t.waiting}封还在路上` : "次回音", C.mint],
      t.voice_seconds ? [clock(t.voice_seconds), "她说给你的语音", C.gold] : [fmt(t.cost), "个鸡腿", C.gold],
      [fmt(report.days), "天，从第一封信算起", null]
    ]);
  };

  const yearCards = (p, y, report) => {
    const years = shownYears(report);
    const gap = 16;
    const width = (CW - gap * (years.length - 1)) / years.length;
    years.forEach((row, index) => {
      const x = PAD + index * (width + gap);
      frame(p, x + 4, y + 4, width - 8, 176, C.paperPanel, C.ink);
      rect(p, x + 20, y + 24, 16, 16, C.years[index]);
      text(p, `${row.year}`, x + 44, y + 18, 24, C.ink);
      const count = fmt(row.asked);
      text(p, count, x + 20, y + 54, 48, C.ink);
      text(p, "封", x + 28 + measure(p, count, 48), y + 72, 24, C.ink);
      const span = row.last_month - row.first_month + 1;
      text(p, monthRange(row), x + 20, y + 112, 24, C.inkMuted);
      text(p, `月均${(row.asked / span).toFixed(1)}封`, x + 20, y + 142, 24, C.inkMuted);
    });
    return y + 196;
  };

  const groupedMonths = (p, y, report) => {
    const years = shownYears(report);
    let lx = PAD;
    years.forEach((row, index) => {
      rect(p, lx, y + 4, 20, 20, C.years[index]);
      text(p, `${row.year}`, lx + 28, y, 24, C.inkMuted);
      lx += 28 + measure(p, `${row.year}`, 24) + 28;
    });
    const plot = 200;
    const top = y + 72;
    const baseline = top + plot;
    const maxCount = Math.max(1, ...years.flatMap((row) => row.monthly));
    const slot = CW / 12;
    const barWidth = Math.max(4, Math.floor((slot - 8) / years.length / 4) * 4);
    rect(p, PAD, baseline, CW, 4, C.paperLine);
    let peakDrawn = false;
    for (let month = 0; month < 12; month += 1) {
      const groupX = PAD + month * slot + (slot - barWidth * years.length) / 2;
      years.forEach((row, index) => {
        const count = row.monthly[month];
        const height = count ? Math.max(4, Math.round(count / maxCount * plot / 4) * 4) : 0;
        rect(p, groupX + index * barWidth, baseline - height, barWidth, height, C.years[index]);
        if (count === maxCount && !peakDrawn) {
          text(p, `${count}`, groupX + index * barWidth + barWidth / 2, baseline - height - 30, 24, C.ink, "center");
          peakDrawn = true;
        }
      });
      text(p, `${month + 1}`, PAD + month * slot + slot / 2, baseline + 12, 24, C.inkMuted, "center");
    }
    return baseline + 52;
  };

  const highlightRows = (p, y, report) => {
    const rows = [];
    if (report.peak) rows.push([C.gold, "最上头", `${monthName(report.peak.month)}，一个月${report.peak.count}封`]);
    if (report.streak && report.streak.months > 1)
      rows.push([C.mint, "没断更", `${monthName(report.streak.start)}—${monthName(report.streak.end)}，连续${report.streak.months}个月都有信`]);
    if (report.gap)
      rows.push([C.gray, "空窗期", `${monthName(report.gap.start)}${report.gap.months > 1 ? `—${monthName(report.gap.end)}` : ""}，一封没写`]);
    rows.forEach(([color, label, detail]) => {
      const lines = wrap(p, detail, CW - 180, 24);
      const height = lines.length * 36 + 20;
      rect(p, PAD, y, CW, height, C.paperPanel);
      rect(p, PAD, y, 8, height, color);
      text(p, label, PAD + 28, y + 10, 24, C.accent);
      drawLines(p, lines, PAD + 150, y + 10, 24, C.ink, 36);
      y += height + 12;
    });
    return y;
  };

  const replyTable = (p, y, report) => {
    const years = report.years.slice(-3);
    const labelWidth = 240;
    const columnWidth = (CW - labelWidth) / years.length;
    years.forEach((row, index) => {
      const x = PAD + labelWidth + index * columnWidth;
      rect(p, x, y + 6, 16, 16, yearColor(report, row.year));
      text(p, `${row.year}`, x + 24, y, 24, C.lightMuted);
    });
    y += 40;
    const rows = [
      ["开口说（语音/视频）", (row) => `${row.spoken}/${row.answered}`],
      ["平均每条语音", (row) => (row.voice_average ? `${row.voice_average}秒` : "—")],
      ["语音总时长", (row) => (row.voice_seconds ? minutesSeconds(row.voice_seconds) : "—")],
      ["等回复（中位数）", (row) => (row.median_wait_hours === null ? "—" : hoursLabel(row.median_wait_hours))],
      ["一天内回复", (row) => (row.within_day === null ? "—" : `${row.within_day}%`)],
      ["深夜回复", (row) => (row.late_night === null ? "—" : `${row.late_night}%`)]
    ];
    rows.forEach(([label, value]) => {
      rect(p, PAD, y, CW, 2, C.line);
      text(p, label, PAD, y + 12, 24, C.light);
      years.forEach((row, index) => text(p, value(row), PAD + labelWidth + index * columnWidth, y + 12, 24, C.light));
      y += 48;
    });
    rect(p, PAD, y, CW, 2, C.line);
    return y + 16;
  };

  const replyHours = (p, y, report) => {
    const years = shownYears(report);
    const order = [...Array(24).keys()].map((index) => (index + 12) % 24);
    const totals = order.map((hour) => years.reduce((sum, row) => sum + row.reply_hours[hour], 0));
    const maxTotal = Math.max(1, ...totals);
    const plot = 200;
    const top = y + 48;
    const baseline = top + plot;
    const slot = CW / 24;
    const barWidth = Math.floor((slot - 4) / 4) * 4;
    const nightStart = order.indexOf(23), nightEnd = order.indexOf(4);
    rect(p, PAD + nightStart * slot, top - 8, (nightEnd - nightStart + 1) * slot, plot + 8, C.panel);
    text(p, "深夜档23—5点", PAD + nightStart * slot + 8, top - 44, 24, C.gold);
    order.forEach((hour, index) => {
      let stackTop = baseline;
      years.forEach((row, yearIndex) => {
        const count = row.reply_hours[hour];
        if (!count) return;
        const height = Math.max(4, Math.round(count / maxTotal * plot / 4) * 4);
        stackTop -= height;
        rect(p, PAD + index * slot + (slot - barWidth) / 2, stackTop, barWidth, height, C.years[yearIndex]);
      });
      if (index % 3 === 0) text(p, `${hour}`, PAD + index * slot + slot / 2, baseline + 12, 24, C.lightMuted, "center");
    });
    rect(p, PAD, baseline, CW, 4, C.line);
    return baseline + 52;
  };

  const habitCards = (p, y, habits) => {
    const marks = ["①", "②", "③"];
    habits.forEach((habit, index) => {
      const lines = wrap(p, habit.detail, CW - 48, 24);
      const height = 24 + 36 + lines.length * 36 + 20;
      frame(p, PAD + 4, y, CW - 8, height, C.panel, C.line);
      text(p, `${marks[index] || "·"} ${habit.title}`, PAD + 24, y + 20, 24, C.coral);
      drawLines(p, lines, PAD + 24, y + 56, 24, C.light, 36);
      y += height + 20;
    });
    return y;
  };

  const storyBlocks = (p, y, report) => {
    report.stories.forEach((story) => {
      const row = report.years.find((item) => item.year === story.year);
      const color = yearColor(report, story.year);
      const top = y;
      const badge = `${story.year}`;
      const badgeWidth = measure(p, badge, 24) + 20;
      rect(p, PAD + 24, y, badgeWidth, 36, color);
      text(p, badge, PAD + 34, y + 6, 24, C.ink);
      text(p, story.title, PAD + 40 + badgeWidth, y - 4, 36, C.ink);
      if (row) {
        text(p, `${monthRange(row)} · ${row.asked}封`, W - PAD, y + 6, 24, C.inkMuted, "right");
      }
      y = para(p, story.summary, PAD + 24, y + 52, CW - 24, 24, C.ink, 36);
      if (story.quote) {
        const lines = wrap(p, `“${story.quote}”`, CW - 72, 24);
        const height = 20 + lines.length * 36 + 8 + 36 + 16;
        frame(p, PAD + 28, y + 16, CW - 32, height, C.paper, C.ink);
        drawLines(p, lines, PAD + 48, y + 36, 24, C.ink, 36);
        text(p, `—— ${report.member_name} · ${story.quote_date}`, W - PAD - 24, y + 36 + lines.length * 36 + 8, 24, C.inkMuted, "right");
        y += 16 + height + 4;
      }
      rect(p, PAD, top - 4, 8, y - top + 8, color);
      y += 40;
    });
    return y;
  };

  const letterLayout = (p, report) => {
    p.hangPunctuation = true;
    const t = report.totals;
    let y = letterHeader(p, 0, report);
    y = letterTiles(p, y, report);
    let dark = true;
    const section = (wantDark, render) => {
      if (dark !== wantDark) { y = divider(p, y, dark ? C.dark : C.paper, wantDark ? C.dark : C.paper); dark = wantDark; }
      const start = y;
      const end = render({ ...p, draw: false }, start) + 24;
      background(p, start, end - start, wantDark ? C.dark : C.paper);
      render(p, start);
      y = end;
    };
    let chapterNumber = 0;
    const nextTag = () => `CH.${++chapterNumber}`;

    const counts = shownYears(report).map((row) => row.asked);
    const growing = counts.length > 1 && counts.every((count, index) => index === 0 || count > counts[index - 1]);
    const mailLead = counts.length > 1
      ? `${growing ? "一年比一年写得多" : "每年写的信"}：${counts.join(" → ")}。`
      : `${report.years[0] ? report.years[0].year : ""}年，你写了${t.asked}封。`;
    const mailTag = nextTag();
    section(false, (q, sy) => {
      let yy = chapter(q, sy, false, mailTag, "MAIL LOG", "每个月，投了几封信？", mailLead, "按你提问的时间算（北京时间）。");
      yy = yearCards(q, yy + 24, report);
      yy = groupedMonths(q, yy + 16, report);
      return highlightRows(q, yy + 8, report);
    });

    if (report.wrote.title || report.topics.length) {
      const questTag = nextTag();
      section(false, (q, sy) => {
        let yy = chapter(q, sy, false, questTag, "QUEST LOG", "你都写给她什么？", report.wrote.title, report.wrote.detail);
        if (report.topics.length) yy = topicChips(q, yy + 20, report.topics, C.paperPanel, C.accent, C.ink);
        return yy;
      });
    }

    if (t.answered) {
      const share = t.spoken / t.answered;
      const lead = share >= 0.8 ? "几乎每次，她都开口说给你听。" : share >= 0.5 ? "一多半的时候，她开口说给你听。" : "她更常打字回你。";
      const average = t.voice_seconds && t.spoken ? `，平均每条${Math.round(t.voice_seconds / t.spoken)}秒` : "";
      const waits = report.years.filter((row) => row.median_wait_hours !== null);
      const fastest = waits.length > 1 ? waits.reduce((best, row) => (row.median_wait_hours < best.median_wait_hours ? row : best)) : null;
      const voiceTag = nextTag();
      section(true, (q, sy) => {
        let yy = chapter(q, sy, true, voiceTag, "VOICE LOG", "她是怎么回你的？", lead, `${t.answered}次回复里${t.spoken}次是语音或视频${average}。`);
        yy = replyTable(q, yy + 24, report);
        if (fastest) {
          yy = para(q, `▶ ${fastest.year}年回得最快：一半的翻牌${hoursLabel(fastest.median_wait_hours)}内就有回音${fastest.within_day !== null ? `，${fastest.within_day}%一天内回复` : ""}。`,
            PAD, yy + 8, CW, 24, C.light, 36);
        }
        yy = para(q, "她几点回你？（北京时间，从中午12点起）", PAD, yy + 32, CW, 36, C.light, 48);
        yy = replyHours(q, yy + 8, report);
        if (report.habits.length) {
          yy = para(q, "她的回信小习惯", PAD, yy + 24, CW, 36, C.light, 48);
          yy = habitCards(q, yy + 16, report.habits);
        }
        return yy;
      });
    }

    if (report.stories.length) {
      const count = report.stories.length;
      const title = count > 1 ? `${NUMERALS[count] || count}年，${NUMERALS[count] || count}段剧情` : "这一年的剧情";
      const storyTag = nextTag();
      section(false, (q, sy) => {
        const yy = chapter(q, sy, false, storyTag, "STORY MODE", title, "", "");
        return storyBlocks(q, yy + 28, report);
      });
    }
    if (!dark) y = divider(p, y, C.paper, C.dark);
    const headline = t.waiting ? `第${t.asked}封，还在路上` : `第${t.asked + 1}封，等你寄出`;
    const subline = t.waiting && report.waiting_since ? `${report.waiting_since}寄出，等她开口。` : "下一封，想和她说什么？";
    return footer(p, y, `数据：登录后读取一次的口袋48翻牌记录，只统计写给${report.member_name}的，时间按北京时间。语音时长按回答音频的长度计算。语音和视频回答由 OpenAI 转成文字，话题、习惯和剧情由大模型总结，可能有出入；引用的原话都核对过出自回答原文。`,
      headline, subline);
  };

  registerLayout("flip_member", {
    images: async (report, loadImage) => ({
      fan: await loadImage(report.fan_avatar),
      member: await loadImage(report.member_avatar)
    }),
    draw: letterLayout,
    fileName: (report) => `口袋48翻牌年报-${report.display_name || "我"}-${report.member_name}.png`
  });

  // ---------- page wiring ----------
  const page = document.querySelector("#flip-page");
  if (!page) return;
  const statusBox = document.querySelector("#flip-status");
  const output = document.querySelector("#flip-output");
  const canvas = document.querySelector("#flip-canvas");
  const form = document.querySelector("#flip-form");
  const sendButton = document.querySelector("#flip-send");
  const submit = document.querySelector("#flip-submit");
  const codeInput = document.querySelector("#flip-code");
  let attemptId = null;
  let currentReport = null;
  let currentJob = null;
  let cooldownTimer = null;

  const showStatus = (message, isError = false) => {
    statusBox.hidden = false;
    statusBox.textContent = message;
    statusBox.classList.toggle("is-error", isError);
  };
  const errorMessage = (body, fallback) => (body && body.error && body.error.message) || (body && body.detail ? "输入有误，请检查手机号和验证码" : fallback);
  const shareUrl = (jobId) => `${window.location.origin}/report/flips?job=${jobId}`;
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || "";
  const postJson = async (url, body) => {
    const response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json", "X-CSRF-Token": csrf() },
      body: JSON.stringify(body)
    });
    let data = null;
    try { data = await response.json(); } catch { data = null; }
    return { response, data };
  };

  // Recent reports live only in this browser; the random job link is the key.
  const HISTORY_KEY = "p48-flip-jobs";
  const readHistory = () => {
    try {
      const cutoff = Date.now() - 7 * 86400000;
      return JSON.parse(window.localStorage.getItem(HISTORY_KEY) || "[]").filter((item) => item.created > cutoff);
    } catch {
      return [];
    }
  };
  const writeHistory = (items) => {
    try { window.localStorage.setItem(HISTORY_KEY, JSON.stringify(items.slice(0, 10))); } catch { /* storage may be disabled */ }
  };
  const showHistory = async () => {
    const box = document.querySelector("#flip-history");
    const list = document.querySelector("#flip-history-list");
    if (!box || !list) return;
    const kept = [];
    list.replaceChildren();
    for (const item of readHistory()) {
      let label = "";
      try {
        const response = await fetch(`/api/flip-reports/${item.id}`, { headers: { Accept: "application/json" } });
        if (response.status === 404) continue;
        const job = await response.json();
        label = { completed: "已完成", failed: "生成失败", queued: "排队中", running: "生成中" }[job.status] || "";
      } catch {
        label = "";
      }
      kept.push(item);
      const row = document.createElement("li");
      const link = document.createElement("a");
      link.href = `/report/flips?job=${item.id}`;
      link.textContent = item.label || "翻牌年报";
      const meta = document.createElement("small");
      meta.textContent = ` ${new Date(item.created).toLocaleString("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" })}${label ? ` · ${label}` : ""}`;
      row.append(link, meta);
      list.append(row);
    }
    writeHistory(kept);
    box.hidden = kept.length === 0;
  };

  const showLinkBox = (jobId) => {
    let box = document.querySelector("#flip-link-box");
    if (!box) {
      box = document.createElement("div");
      box.id = "flip-link-box";
      box.className = "report-link-box";
      statusBox.after(box);
    }
    box.replaceChildren();
    const caption = document.createElement("span");
    caption.textContent = "你的专属链接（7 天内有效，只有拿到链接的人能看）：";
    const link = document.createElement("a");
    link.href = `/report/flips?job=${jobId}`;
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

  const addHotspots = (wrapElement, hotspots, height, report) => {
    wrapElement.querySelectorAll(".report-hotspot").forEach((element) => element.remove());
    hotspots.forEach((spot) => {
      const element = document.createElement(spot.action === "create" ? "a" : "button");
      element.className = "report-hotspot";
      if (spot.action === "create") {
        element.href = "/report/flips";
        element.setAttribute("aria-label", "生成你的翻牌年报");
      } else {
        element.type = "button";
        element.setAttribute("aria-label", "下载这张海报");
        element.addEventListener("click", () => downloadPoster(report));
      }
      Object.assign(element.style, {
        left: `${spot.x / W * 100}%`, top: `${spot.y / height * 100}%`,
        width: `${spot.w / W * 100}%`, height: `${spot.h / height * 100}%`
      });
      wrapElement.append(element);
    });
  };

  const describe = (job) => {
    const later = "可以先关掉页面，7 天内打开专属链接就能看到结果。";
    if (job.status === "queued") return `排队中，前面还有${Math.max(0, job.queue_position - 1)}位。${later}`;
    if (job.status === "running") return `${job.progress || "正在生成"}……${later}`;
    return job.progress || "";
  };

  const poll = async (jobId) => {
    currentJob = jobId;
    for (;;) {
      if (currentJob !== jobId) return;
      let job;
      try {
        const response = await fetch(`/api/flip-reports/${jobId}`, { headers: { Accept: "application/json" } });
        job = await response.json();
        if (!response.ok) { showStatus(errorMessage(job, "报告不存在或已过期"), true); return; }
      } catch {
        showStatus("网络有点问题，正在重试……", true);
        await new Promise((resolve) => setTimeout(resolve, 4000));
        continue;
      }
      if (job.status === "completed") {
        if (page.dataset.share) statusBox.hidden = true;
        else showStatus("生成好了！可以下载 PNG，或者复制链接分享（7 天内有效）。");
        currentReport = job.result;
        output.hidden = false;
        const shareWrap = document.querySelector("#flip-poster-wrap");
        const rendered = await renderPoster(canvas, job.result, { interactive: Boolean(shareWrap) });
        if (shareWrap) addHotspots(shareWrap, rendered.hotspots, rendered.height, job.result);
        return;
      }
      if (job.status === "failed") {
        showStatus(job.error ? job.error.message : "生成失败，请稍后再试", true);
        return;
      }
      showStatus(describe(job));
      await new Promise((resolve) => setTimeout(resolve, 3000));
    }
  };

  if (page.dataset.jobId) {
    poll(page.dataset.jobId);
    return;
  }

  const startCooldown = (seconds) => {
    clearInterval(cooldownTimer);
    let remaining = seconds;
    sendButton.disabled = true;
    sendButton.textContent = `重新发送（${remaining}）`;
    cooldownTimer = setInterval(() => {
      remaining -= 1;
      if (remaining <= 0) {
        clearInterval(cooldownTimer);
        sendButton.disabled = false;
        sendButton.textContent = "重新发送";
        return;
      }
      sendButton.textContent = `重新发送（${remaining}）`;
    }, 1000);
  };

  // Which version: undefined for all members, null when "one member" is picked but none chosen yet.
  const memberPicker = document.querySelector("#flip-member-picker");
  const memberSearch = document.querySelector("#flip-member-search");
  const memberSelect = document.querySelector("#flip-member");
  const chosenMember = () => {
    if (document.querySelector("input[name='flip-version']:checked")?.value !== "member") return undefined;
    const option = memberSelect.selectedOptions[0];
    if (!option || !option.value) return null;
    return { id: option.value, name: option.textContent.trim().split(" · ")[0] };
  };
  document.querySelectorAll("input[name='flip-version']").forEach((radio) => radio.addEventListener("change", () => {
    memberPicker.hidden = radio.value !== "member" || !radio.checked;
  }));
  if (memberSearch && memberSelect) {
    // Rebuild the option list instead of hiding options: Safari ignores hidden <option>s.
    const allMembers = Array.from(memberSelect.options).filter((option) => option.value).map((option) => ({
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

  const phone = () => ({
    area: document.querySelector("#flip-area").value,
    mobile: document.querySelector("#flip-mobile").value.replace(/\s+/g, "")
  });

  const sendCode = async (challengeAnswer = null) => {
    const { area, mobile } = phone();
    if (!/^[0-9]{5,15}$/.test(mobile)) { showStatus("请填写正确的手机号。", true); return; }
    sendButton.disabled = true;
    showStatus("正在发送验证码……");
    try {
      const { response, data } = await postJson("/api/flip-reports/sms", {
        area, mobile, attempt_id: attemptId, challenge_answer: challengeAnswer
      });
      if (!response.ok) { showStatus(errorMessage(data, "发送失败，请稍后再试"), true); sendButton.disabled = false; return; }
      attemptId = data.attempt_id;
      const challengeBox = document.querySelector("#flip-challenge");
      if (data.challenge) {
        document.querySelector("#flip-challenge-question").textContent = data.challenge.question;
        const options = document.querySelector("#flip-challenge-options");
        options.replaceChildren(...data.challenge.options.map((option) => {
          const button = document.createElement("button");
          button.type = "button";
          button.className = "secondary-button";
          button.textContent = option;
          button.addEventListener("click", () => sendCode(option));
          return button;
        }));
        challengeBox.hidden = false;
        showStatus("口袋48要先答一道题，选好后会自动发送验证码。");
        sendButton.disabled = false;
        return;
      }
      challengeBox.hidden = true;
      if (!data.sent) { showStatus("口袋48没有发出验证码，请稍后再试。", true); sendButton.disabled = false; return; }
      codeInput.disabled = false;
      submit.disabled = false;
      codeInput.focus();
      showStatus("验证码已发送，请查看短信。");
      startCooldown(60);
    } catch {
      showStatus("发送失败，请稍后再试", true);
      sendButton.disabled = false;
    }
  };

  sendButton?.addEventListener("click", () => sendCode());

  form?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const code = codeInput.value.trim();
    const member = chosenMember();
    if (member === null) { showStatus("请先选一位成员，或者选“和全部成员”。", true); return; }
    if (!attemptId) { showStatus("请先发送验证码。", true); return; }
    if (!/^[0-9]{4,8}$/.test(code)) { showStatus("验证码应该是 4 到 8 位数字。", true); return; }
    submit.disabled = true;
    output.hidden = true;
    showStatus("正在登录并读取你的翻牌，可能要十几秒……");
    try {
      const { response, data } = await postJson("/api/flip-reports", {
        ...phone(), attempt_id: attemptId, code, member_pocket_id: member ? member.id : null
      });
      if (!response.ok) {
        showStatus(errorMessage(data, "登录失败，请检查验证码"), true);
        submit.disabled = false;
        return;
      }
      codeInput.value = "";
      codeInput.disabled = true;
      attemptId = null;
      history.replaceState(null, "", `/report/flips?job=${data.id}`);
      const label = member ? `和${member.name}的翻牌` : "和全部成员的翻牌";
      writeHistory([{ id: data.id, label, created: Date.now() }, ...readHistory().filter((item) => item.id !== data.id)]);
      showLinkBox(data.id);
      poll(data.id);
    } catch {
      showStatus("提交失败，请稍后再试", true);
      submit.disabled = false;
    }
  });

  document.querySelector("#flip-download")?.addEventListener("click", () => {
    if (currentReport) downloadPoster(currentReport);
  });
  document.querySelector("#flip-copy-link")?.addEventListener("click", async () => {
    const url = currentJob ? shareUrl(currentJob) : window.location.href;
    try {
      await navigator.clipboard.writeText(url);
      showStatus("链接已复制，7 天内有效。打开后只显示这张海报。");
    } catch {
      showStatus(url);
    }
  });

  document.querySelectorAll(".flip-sample").forEach((sample) => {
    let sampleRendered = false;
    sample.addEventListener("toggle", async () => {
      if (!sample.open || sampleRendered) return;
      sampleRendered = true;
      try {
        const response = await fetch(sample.dataset.sampleUrl, { headers: { Accept: "application/json" } });
        await renderPoster(sample.querySelector("canvas"), await response.json());
      } catch {
        sampleRendered = false;
      }
    });
  });

  showHistory();
})();
