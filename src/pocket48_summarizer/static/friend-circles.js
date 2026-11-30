(() => {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";
  const MEMBER_SPACING = 48;
  const CIRCLE_PADDING = 26;
  const CIRCLE_GAP = 34;
  const TEAM_GAP = 50;
  const GROUP_GAP = 110;
  const TERRITORY_MARGIN = 40;
  // Ink colours for each group; teams in a group take turns at lighter and darker washes of it.
  const GROUP_INKS = {
    SNH48: ["#3d5a80", "#52708f", "#2f4a6b", "#6a86a3", "#46627f"],
    GNZ48: ["#a8503a", "#bd6a4f", "#8f412e", "#c98363", "#9d5a46"],
    BEJ48: ["#a07d3b", "#b69252", "#87692f", "#c3a468"],
    CKG48: ["#4f7d5c", "#638f6e", "#3f6a4b", "#7ba184"],
    CGT48: ["#6d5a8a", "#806d9c", "#5a4a75", "#9483ad"],
    IDFT: ["#3f7f7a", "#559590"],
  };
  const OTHER_INKS = ["#6b665e", "#827c72"];
  const MIN_VIEW_WIDTH = 120;
  const FOCUS_MIN_WIDTH = 360;

  const svg = document.querySelector("#circle-map");
  if (!svg) return;
  const panel = document.querySelector("#circle-panel");
  const status = document.querySelector("#circle-status");
  const search = document.querySelector("#circle-search");
  const nameList = document.querySelector("#circle-member-names");

  const escapeHtml = (text) => String(text).replace(/[&<>"']/g, (character) => `&#${character.charCodeAt(0)};`);

  const element = (tag, attributes = {}, parent = null) => {
    const node = document.createElementNS(SVG_NS, tag);
    Object.entries(attributes).forEach(([key, value]) => node.setAttribute(key, value));
    if (parent) parent.appendChild(node);
    return node;
  };

  // Members sit on a sunflower spiral inside their circle, the most connected one in the middle.
  const layoutCircle = (memberIds) => {
    const offsets = memberIds.map((memberId, index) => {
      const angle = index * 2.39996;
      const distance = MEMBER_SPACING * Math.sqrt(index);
      return { memberId, x: Math.cos(angle) * distance, y: Math.sin(angle) * distance };
    });
    return { offsets, radius: MEMBER_SPACING * Math.sqrt(memberIds.length) + CIRCLE_PADDING };
  };

  // Places items (biggest first) along a spiral from the centre, each at the first spot that overlaps
  // none placed so far, and returns the radius of the whole pack around its centre.
  const pack = (items, gap) => {
    const placed = [];
    [...items].sort((first, second) => second.radius - first.radius).forEach((item) => {
      for (let step = 0; ; step += 1) {
        const x = Math.cos(step * 0.35) * step * 6;
        const y = Math.sin(step * 0.35) * step * 6;
        if (placed.every((other) => Math.hypot(other.x - x, other.y - y) >= other.radius + item.radius + gap)) {
          placed.push(Object.assign(item, { x, y }));
          break;
        }
      }
    });
    return Math.max(...placed.map((item) => Math.hypot(item.x, item.y) + item.radius));
  };

  // Circles are packed into their team's territory, teams into their group's, then the groups
  // together, so each team and each group fills one patch of the map.
  const placeCircles = (circles) => {
    const teams = new Map();
    circles.forEach((circle) => {
      if (!teams.has(circle.teamKey)) teams.set(circle.teamKey, { groupName: circle.groupName, circles: [] });
      teams.get(circle.teamKey).circles.push(circle);
    });
    teams.forEach((team) => { team.radius = pack(team.circles, CIRCLE_GAP); });
    const groups = new Map();
    teams.forEach((team) => {
      if (!groups.has(team.groupName)) groups.set(team.groupName, { teams: [] });
      groups.get(team.groupName).teams.push(team);
    });
    groups.forEach((group) => { group.radius = pack(group.teams, TEAM_GAP); });
    pack([...groups.values()], GROUP_GAP);
    groups.forEach((group) => group.teams.forEach((team) => {
      team.x += group.x;
      team.y += group.y;
      team.circles.forEach((circle) => {
        circle.x += team.x;
        circle.y += team.y;
      });
    }));
    return teams;
  };

  const fitBox = (points, margin) => {
    const xs = points.flatMap((point) => [point.x - point.r, point.x + point.r]);
    const ys = points.flatMap((point) => [point.y - point.r, point.y + point.r]);
    const left = Math.min(...xs) - margin;
    const top = Math.min(...ys) - margin;
    return { x: left, y: top, w: Math.max(...xs) + margin - left, h: Math.max(...ys) + margin - top };
  };

  const render = (data) => {
    const members = new Map(data.members.map((member) => [member.member_pocket_id, member]));
    const maxTeammateTie = Math.max(...data.members.map((member) => member.closest_teammate));
    const maxWeight = Math.max(...data.links.map((link) => link.weight));
    // A circle goes to the group most of its members are in, then to that group's most common team.
    // A tie prefers a regular team to trainees, since trainees moved between groups (like 谭思慧,
    // sent from CGT48 to SNH48's trainees) would otherwise pull their old circle into the wrong group.
    const circles = data.circles.map((circle, index) => {
      const groupCounts = new Map();
      const teamCounts = new Map();
      circle.members.forEach((memberId) => {
        const member = members.get(memberId);
        groupCounts.set(member.group_name, (groupCounts.get(member.group_name) || 0) + 1);
        const key = `${member.group_name} ${member.team_name}`;
        teamCounts.set(key, (teamCounts.get(key) || 0) + 1);
      });
      const groupName = [...groupCounts.entries()].reduce((best, entry) => (entry[1] > best[1] ? entry : best))[0];
      const teamKey = [...teamCounts.entries()]
        .filter(([key]) => key.startsWith(`${groupName} `))
        .reduce((best, entry) => (entry[1] > best[1] || (entry[1] === best[1] && best[0].endsWith("预备生")) ? entry : best))[0];
      return { index, memberIds: circle.members, teamKey, groupName, ...layoutCircle(circle.members) };
    });
    const teams = placeCircles(circles);
    const inkOf = new Map();
    const teamsByGroup = new Map();
    // Every member's own team gets an ink, including teams whose members all sit in other teams' circles.
    [...new Set(data.members.map((member) => `${member.group_name} ${member.team_name}`))].sort().forEach((teamKey) => {
      const groupName = teamKey.split(" ")[0];
      const used = teamsByGroup.get(groupName) || 0;
      const inks = GROUP_INKS[groupName] || OTHER_INKS;
      inkOf.set(teamKey, inks[used % inks.length]);
      teamsByGroup.set(groupName, used + 1);
    });
    circles.forEach((circle) => circle.offsets.forEach((offset) => {
      const member = members.get(offset.memberId);
      member.x = circle.x + offset.x;
      member.y = circle.y + offset.y;
      // The more she interacts with her closest teammate, the bigger her avatar.
      member.r = 8 + 14 * Math.sqrt(member.closest_teammate / maxTeammateTie);
    }));

    const defs = element("defs", {}, svg);
    // One clip path in each image's own box crops every avatar to a circle.
    const clip = element("clipPath", { id: "circle-avatar-clip", clipPathUnits: "objectBoundingBox" }, defs);
    element("circle", { cx: 0.5, cy: 0.5, r: 0.5 }, clip);
    // Ink wash: noise pushes each territory's edge around, then a blur lets it bleed into the paper.
    const ink = element("filter", { id: "circle-ink", x: "-20%", y: "-20%", width: "140%", height: "140%" }, defs);
    element("feTurbulence", { type: "fractalNoise", baseFrequency: "0.008", numOctaves: "3", seed: "48", result: "noise" }, ink);
    element("feDisplacementMap", { in: "SourceGraphic", in2: "noise", scale: "70", xChannelSelector: "R", yChannelSelector: "G", result: "ragged" }, ink);
    element("feGaussianBlur", { in: "ragged", stdDeviation: "9" }, ink);
    const paper = element("filter", { id: "circle-paper" }, defs);
    element("feTurbulence", { type: "fractalNoise", baseFrequency: "0.9", numOctaves: "2", seed: "7" }, paper);
    element("feColorMatrix", { values: "0 0 0 0 0.45  0 0 0 0 0.4  0 0 0 0 0.33  0 0 0 0.16 0" }, paper);

    const territoryLayer = element("g", {}, svg);
    teams.forEach((team, teamKey) => {
      // Group opacity, not per-shape opacity, so overlapping circles of one team read as a single wash.
      // Territories take the group's ink, so each group reads as one coloured region; teams show in the rings.
      const wash = element("g", { class: "circle-territory", fill: (GROUP_INKS[team.groupName] || OTHER_INKS)[0], filter: "url(#circle-ink)" }, territoryLayer);
      // The team's whole patch plus a swell around each circle gives one irregular region per team.
      element("circle", { cx: team.x, cy: team.y, r: team.radius + TERRITORY_MARGIN / 2 }, wash);
      team.circles.forEach((circle) => element("circle", { cx: circle.x, cy: circle.y, r: circle.radius + TERRITORY_MARGIN }, wash));
    });
    const bubbleLayer = element("g", {}, svg);
    teams.forEach((team, teamKey) => {
      const top = Math.min(...team.circles.map((circle) => circle.y - circle.radius));
      const label = element("text", { class: "circle-territory-label", x: team.x, y: Math.min(top - 24, team.y - team.radius + 10), fill: inkOf.get(teamKey) }, bubbleLayer);
      label.textContent = teamKey;
    });
    const linkLayer = element("g", { class: "circle-links" }, svg);
    const nodeLayer = element("g", {}, svg);
    circles.forEach((circle) => {
      element("circle", { class: "circle-bubble", cx: circle.x, cy: circle.y, r: circle.radius }, bubbleLayer);
      const leaders = circle.memberIds.slice(0, 2).map((memberId) => members.get(memberId).name).join(" · ");
      const label = element("text", { class: "circle-bubble-label", x: circle.x, y: circle.y - circle.radius - 8 }, bubbleLayer);
      label.textContent = circle.memberIds.length > 2 ? `${leaders} 等 ${circle.memberIds.length} 人` : leaders;
    });
    const linkElements = data.links.map((link) => {
      const source = members.get(link.source);
      const target = members.get(link.target);
      const line = element("line", {
        x1: source.x, y1: source.y, x2: target.x, y2: target.y,
        "stroke-width": 0.6 + 3.4 * Math.sqrt(link.weight / maxWeight),
      }, linkLayer);
      return { link, line };
    });
    const nodeElements = new Map();
    data.members.forEach((member) => {
      const group = element("g", { class: "circle-node", "data-member": member.member_pocket_id, tabindex: "0" }, nodeLayer);
      element("circle", { cx: member.x, cy: member.y, r: member.r, fill: inkOf.get(`${member.group_name} ${member.team_name}`) }, group);
      if (member.has_avatar) {
        const inner = member.r - 3;
        element("image", {
          href: `/api/member-reports/${encodeURIComponent(member.member_pocket_id)}/avatar`,
          x: member.x - inner, y: member.y - inner, width: inner * 2, height: inner * 2,
          "clip-path": "url(#circle-avatar-clip)", preserveAspectRatio: "xMidYMid slice",
        }, group);
      }
      const label = element("text", { x: member.x, y: member.y + member.r + 11 }, group);
      label.textContent = member.name;
      nodeElements.set(member.member_pocket_id, group);
      const option = document.createElement("option");
      option.value = member.name;
      nameList.appendChild(option);
    });

    const fullView = fitBox(data.members, 160);
    // Paper grain under everything, three map-widths wide so panning past the edge still shows paper.
    svg.insertBefore(element("rect", {
      x: fullView.x - fullView.w, y: fullView.y - fullView.h, width: fullView.w * 3, height: fullView.h * 3,
      filter: "url(#circle-paper)",
    }), territoryLayer);
    let view = { ...fullView };
    const applyView = () => svg.setAttribute("viewBox", `${view.x} ${view.y} ${view.w} ${view.h}`);
    const zoomAround = (factor, centerX, centerY) => {
      const width = Math.min(fullView.w * 3, Math.max(MIN_VIEW_WIDTH, view.w * factor));
      const scale = width / view.w;
      view = { x: centerX - (centerX - view.x) * scale, y: centerY - (centerY - view.y) * scale, w: width, h: view.h * scale };
      applyView();
    };
    const toMapPoint = (clientX, clientY) => {
      const box = svg.getBoundingClientRect();
      const scale = Math.max(view.w / box.width, view.h / box.height);
      return {
        x: view.x + (clientX - box.left - box.width / 2) * scale + view.w / 2,
        y: view.y + (clientY - box.top - box.height / 2) * scale + view.h / 2,
      };
    };
    // rightInset keeps the target clear of the side panel, which covers the map's right edge on wide screens.
    const showView = (target, rightInset = 0) => {
      const box = svg.getBoundingClientRect();
      const usableWidth = box.width - rightInset;
      const width = Math.max(MIN_VIEW_WIDTH, target.w, target.h * usableWidth / box.height);
      const unitsPerPixel = width / usableWidth;
      view = {
        x: target.x + target.w / 2 - width / 2, y: target.y + target.h / 2 - box.height * unitsPerPixel / 2,
        w: box.width * unitsPerPixel, h: box.height * unitsPerPixel,
      };
      applyView();
    };

    const focus = (memberId) => {
      const member = members.get(memberId);
      const partnerIds = new Set(member.partners.map((partner) => partner.member_pocket_id).filter((id) => members.has(id)));
      svg.classList.add("is-focused");
      nodeElements.forEach((node, id) => {
        node.classList.toggle("is-selected", id === memberId);
        node.classList.toggle("is-partner", partnerIds.has(id));
      });
      linkElements.forEach(({ link, line }) => {
        line.classList.toggle("is-highlighted", link.source === memberId || link.target === memberId);
      });
      const circle = circles.find((candidate) => candidate.memberIds.includes(memberId));
      const circleNames = circle.memberIds.filter((id) => id !== memberId).map((id) => members.get(id).name);
      const partnerRows = member.partners.filter((partner) => members.has(partner.member_pocket_id)).map((partner) => {
        const room = partner.room_to + partner.room_from;
        const danmaku = partner.danmaku_to + partner.danmaku_from;
        const parts = [room && `房间留言 ${room}`, danmaku && `弹幕 ${danmaku}`, partner.mention && `提到 ${partner.mention}`].filter(Boolean);
        return `<li><button type="button" data-member="${escapeHtml(partner.member_pocket_id)}">${escapeHtml(members.get(partner.member_pocket_id).name)}</button>`
          + `<span>${partner.total.toLocaleString()} 次<small>${parts.join(" · ")}</small></span></li>`;
      });
      panel.innerHTML = `<button type="button" class="circle-panel-close" aria-label="关闭">×</button>`
        + `<h2>${escapeHtml(member.name)}</h2><p class="report-hint">${escapeHtml(`${member.group_name} ${member.team_name}`)}</p>`
        + `<h3>最亲近的成员</h3><ol>${partnerRows.join("")}</ol>`
        + `<h3>同一个圈</h3><p>${circleNames.length ? escapeHtml(circleNames.join("、")) : "她和圈里大多数人都没有来往，单独一个人。"}</p>`
        + `<a class="circle-panel-link" href="/report/member/${encodeURIComponent(member.member_pocket_id)}">看她的成员年报 →</a>`;
      panel.hidden = false;
      const panelCoversMap = getComputedStyle(panel).position === "absolute";
      // Zoom to her own circle; a member alone gets some room around her so it doesn't zoom in too far.
      const circleBox = fitBox([{ x: circle.x, y: circle.y, r: circle.radius }], 40);
      const focusWidth = Math.max(circleBox.w, FOCUS_MIN_WIDTH);
      showView({ x: circle.x - focusWidth / 2, y: circle.y - focusWidth / 2, w: focusWidth, h: focusWidth },
               panelCoversMap ? panel.offsetWidth + 24 : 0);
    };
    const clearFocus = () => {
      svg.classList.remove("is-focused");
      nodeElements.forEach((node) => node.classList.remove("is-selected", "is-partner"));
      linkElements.forEach(({ line }) => line.classList.remove("is-highlighted"));
      panel.hidden = true;
    };

    panel.addEventListener("click", (event) => {
      const button = event.target.closest("button");
      if (!button) return;
      if (button.classList.contains("circle-panel-close")) clearFocus();
      else focus(button.dataset.member);
    });
    search.addEventListener("change", () => {
      const member = data.members.find((candidate) => candidate.name === search.value.trim());
      if (member) focus(member.member_pocket_id);
    });
    document.querySelectorAll("[data-zoom]").forEach((button) => button.addEventListener("click", () => {
      if (button.dataset.zoom === "reset") {
        clearFocus();
        showView(fullView);
        return;
      }
      zoomAround(button.dataset.zoom === "in" ? 0.7 : 1 / 0.7, view.x + view.w / 2, view.y + view.h / 2);
    }));
    nodeLayer.addEventListener("keydown", (event) => {
      const node = event.target.closest(".circle-node");
      if (node && event.key === "Enter") focus(node.dataset.member);
    });

    svg.addEventListener("wheel", (event) => {
      event.preventDefault();
      const point = toMapPoint(event.clientX, event.clientY);
      zoomAround(Math.exp(event.deltaY * 0.0015), point.x, point.y);
    }, { passive: false });

    // One pointer pans, two pointers pinch; a press that barely moves is a tap on a member.
    const pointers = new Map();
    let pinchDistance = 0;
    let travelled = 0;
    svg.addEventListener("pointerdown", (event) => {
      svg.setPointerCapture(event.pointerId);
      pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
      travelled = 0;
      if (pointers.size === 2) {
        const [first, second] = [...pointers.values()];
        pinchDistance = Math.hypot(first.x - second.x, first.y - second.y);
      }
    });
    svg.addEventListener("pointermove", (event) => {
      const previous = pointers.get(event.pointerId);
      if (!previous) return;
      const current = { x: event.clientX, y: event.clientY };
      pointers.set(event.pointerId, current);
      travelled += Math.hypot(current.x - previous.x, current.y - previous.y);
      if (pointers.size === 1) {
        const before = toMapPoint(previous.x, previous.y);
        const after = toMapPoint(current.x, current.y);
        view = { ...view, x: view.x - (after.x - before.x), y: view.y - (after.y - before.y) };
        applyView();
      } else if (pointers.size === 2) {
        const [first, second] = [...pointers.values()];
        const distance = Math.hypot(first.x - second.x, first.y - second.y);
        const middle = toMapPoint((first.x + second.x) / 2, (first.y + second.y) / 2);
        if (pinchDistance) zoomAround(pinchDistance / distance, middle.x, middle.y);
        pinchDistance = distance;
      }
    });
    const release = (event) => {
      pointers.delete(event.pointerId);
      pinchDistance = 0;
      if (event.type === "pointerup" && pointers.size === 0 && travelled < 6) {
        const node = document.elementFromPoint(event.clientX, event.clientY)?.closest(".circle-node");
        if (node) focus(node.dataset.member);
      }
    };
    svg.addEventListener("pointerup", release);
    svg.addEventListener("pointercancel", release);

    showView(fullView);
    const groupCount = data.circles.filter((circle) => circle.members.length > 1).length;
    const aloneCount = data.circles.length - groupCount;
    status.textContent = `${data.members.length} 位成员，${groupCount} 个圈，另有 ${aloneCount} 位不属于任何圈。`;
  };

  fetch("/api/friend-circles", { headers: { Accept: "application/json" } })
    .then((response) => {
      if (!response.ok) throw new Error(String(response.status));
      return response.json();
    })
    .then((data) => {
      if (!data.members.length) {
        status.textContent = "好友圈还没有生成。";
        return;
      }
      render(data);
    })
    .catch(() => {
      status.textContent = "好友圈读取失败，请稍后刷新重试。";
    });
})();
