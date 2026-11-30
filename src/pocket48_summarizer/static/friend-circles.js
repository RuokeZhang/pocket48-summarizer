(() => {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";
  const MEMBER_SPACING = 40;
  const CIRCLE_PADDING = 26;
  const CIRCLE_GAP = 34;
  const GROUP_COLORS = {
    SNH48: "#7cc4ff", GNZ48: "#ff8bad", BEJ48: "#ffcf6b", CKG48: "#9be38a", CGT48: "#c4a2ff", IDFT: "#8fe3d9",
  };
  const OTHER_COLOR = "#b8bcc8";
  const MIN_VIEW_WIDTH = 120;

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

  // The biggest circle goes in the middle. Each next circle is the one with the most interaction with
  // those already placed, and it goes to the free spot nearest to them, so related circles sit side by side.
  const placeCircles = (circles, links, circleOfMember) => {
    const linkWeight = new Map();
    links.forEach((link) => {
      const first = circleOfMember.get(link.source);
      const second = circleOfMember.get(link.target);
      if (first === second) return;
      [[first, second], [second, first]].forEach(([from, to]) => {
        const key = `${from}:${to}`;
        linkWeight.set(key, (linkWeight.get(key) || 0) + link.weight);
      });
    });
    const placed = [];
    const remaining = [...circles];
    while (remaining.length) {
      const weightToPlaced = (circle) => placed.reduce((sum, other) => sum + (linkWeight.get(`${circle.index}:${other.index}`) || 0), 0);
      remaining.sort((first, second) => weightToPlaced(second) - weightToPlaced(first) || second.memberIds.length - first.memberIds.length);
      const circle = remaining.shift();
      let centerX = 0;
      let centerY = 0;
      const totalWeight = weightToPlaced(circle);
      if (totalWeight) {
        placed.forEach((other) => {
          const weight = linkWeight.get(`${circle.index}:${other.index}`) || 0;
          centerX += other.x * weight / totalWeight;
          centerY += other.y * weight / totalWeight;
        });
      }
      for (let step = 0; ; step += 1) {
        const x = centerX + Math.cos(step * 0.35) * step * 6;
        const y = centerY + Math.sin(step * 0.35) * step * 6;
        if (placed.every((other) => Math.hypot(other.x - x, other.y - y) >= other.radius + circle.radius + CIRCLE_GAP)) {
          placed.push(Object.assign(circle, { x, y }));
          break;
        }
      }
    }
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
    const maxStrength = Math.max(...data.members.map((member) => member.strength));
    const maxWeight = Math.max(...data.links.map((link) => link.weight));
    const circles = data.circles.map((circle, index) => ({ index, memberIds: circle.members, ...layoutCircle(circle.members) }));
    placeCircles(circles, data.links, new Map(circles.flatMap((circle) => circle.memberIds.map((memberId) => [memberId, circle.index]))));
    circles.forEach((circle) => circle.offsets.forEach((offset) => {
      const member = members.get(offset.memberId);
      member.x = circle.x + offset.x;
      member.y = circle.y + offset.y;
      member.r = 8 + 10 * Math.sqrt(member.strength / maxStrength);
    }));

    // One clip path in each image's own box crops every avatar to a circle.
    const clip = element("clipPath", { id: "circle-avatar-clip", clipPathUnits: "objectBoundingBox" }, element("defs", {}, svg));
    element("circle", { cx: 0.5, cy: 0.5, r: 0.5 }, clip);
    const bubbleLayer = element("g", {}, svg);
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
      element("circle", { cx: member.x, cy: member.y, r: member.r, fill: GROUP_COLORS[member.group_name] || OTHER_COLOR }, group);
      if (member.has_avatar) {
        const inner = member.r - 2;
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

    const fullView = fitBox(data.members, 60);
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
        + (circleNames.length ? `<h3>同一个圈</h3><p>${escapeHtml(circleNames.join("、"))}</p>` : "")
        + `<a class="circle-panel-link" href="/report/member/${encodeURIComponent(member.member_pocket_id)}">看她的成员年报 →</a>`;
      panel.hidden = false;
      const panelCoversMap = getComputedStyle(panel).position === "absolute";
      showView(fitBox([member, ...[...partnerIds].map((id) => members.get(id))], 50), panelCoversMap ? panel.offsetWidth + 24 : 0);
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
    status.textContent = `${data.members.length} 位成员，${data.circles.length} 个圈。`;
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
