(() => {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";
  const NAME_ROOM = 9;
  const MEMBER_GAP = 6;
  const CIRCLE_PADDING = 14;
  const CIRCLE_GAP = 34;
  const TEAM_GAP = 50;
  const GROUP_GAP = 110;
  const TERRITORY_MARGIN = 40;
  const TERRITORY_PICTURE_PIXELS = 2048;
  // Official colours from the team and group styles on snh48.com (t_*_color and *_box .col_bg).
  // Trainees have no colour of their own and use their group's; IDFT isn't on the site.
  const TEAM_COLORS = {
    "SNH48 TEAM SII": "#8fcbea", "SNH48 TEAM NII": "#ae86ba", "SNH48 TEAM HII": "#f39800", "SNH48 TEAM X": "#a9cc26",
    "BEJ48 TEAM B": "#e6356c", "BEJ48 TEAM E": "#24b7b5", "BEJ48 TEAM J": "#006ab7",
    "GNZ48 TEAM G": "#abca11", "GNZ48 TEAM NIII": "#f4d020", "GNZ48 TEAM Z": "#ea627b",
    "CKG48 TEAM C": "#ffba07", "CKG48 TEAM K": "#f6564b",
    "CGT48 TEAM CII": "#e60000", "CGT48 TEAM GII": "#00559b",
  };
  const GROUP_COLORS = {
    SNH48: "#63caf3", BEJ48: "#f86e8e", GNZ48: "#7abe2b", CGT48: "#db4e50", CKG48: "#ffcc5a", IDFT: "#3f7f7a",
  };
  const OTHER_COLOR = "#827c72";
  const PICKER_GROUP_ORDER = ["SNH48", "GNZ48", "BEJ48"];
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
  // A first visit asks for every avatar at once, more requests than the server takes at a time
  // (the rest get 503), so an avatar that fails is asked for again a little later.
  const retryAvatar = (image, attribute) => {
    let attempts = 0;
    const url = image.getAttribute(attribute);
    image.addEventListener("error", () => {
      if (attempts >= 3) return;
      attempts += 1;
      setTimeout(() => image.setAttribute(attribute, `${url}?retry=${attempts}`), 1000 * attempts + Math.random() * 1500);
    });
  };

  const layoutCircle = (memberIds, radiusOf) => {
    // Each member's slot leaves room for her name under the avatar; slots pack tightly, biggest first.
    const offsets = memberIds.map((memberId) => ({ memberId, radius: radiusOf(memberId) + NAME_ROOM }));
    return { offsets, radius: pack(offsets, MEMBER_GAP) + CIRCLE_PADDING };
  };

  // Places items (biggest first) on rings outward from the centre, each at the first spot that overlaps
  // none placed so far, and returns the radius of the whole pack around its centre.
  const pack = (items, gap) => {
    const placed = [];
    const fits = (item, x, y) => placed.every((other) => Math.hypot(other.x - x, other.y - y) >= other.radius + item.radius + gap);
    [...items].sort((first, second) => second.radius - first.radius).forEach((item) => {
      // Rings outward from the centre, with spots on each ring spaced a tenth of the item's size apart.
      const step = Math.max(2, item.radius / 10);
      for (let distance = 0; !placed.includes(item); distance += step) {
        const spots = Math.max(1, Math.ceil((2 * Math.PI * distance) / step));
        for (let spot = 0; spot < spots; spot += 1) {
          const angle = (2 * Math.PI * spot) / spots;
          const x = Math.cos(angle) * distance;
          const y = Math.sin(angle) * distance;
          if (fits(item, x, y)) {
            placed.push(Object.assign(item, { x, y }));
            break;
          }
        }
      }
    });
    // Centre the pack on its bounding box, so two or three items don't sit lopsided in their circle.
    const centerX = (Math.min(...placed.map((item) => item.x - item.radius)) + Math.max(...placed.map((item) => item.x + item.radius))) / 2;
    const centerY = (Math.min(...placed.map((item) => item.y - item.radius)) + Math.max(...placed.map((item) => item.y + item.radius))) / 2;
    placed.forEach((item) => {
      item.x -= centerX;
      item.y -= centerY;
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
    // The more she interacts with her closest teammate, the bigger her avatar.
    data.members.forEach((member) => {
      member.r = 14 + 12 * Math.sqrt(member.closest_teammate / maxTeammateTie);
    });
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
      return { index, memberIds: circle.members, teamKey, groupName, ...layoutCircle(circle.members, (memberId) => members.get(memberId).r) };
    });
    const teams = placeCircles(circles);
    const groupColorOf = (groupName) => GROUP_COLORS[groupName] || OTHER_COLOR;
    const inkOf = new Map([...new Set(data.members.map((member) => `${member.group_name} ${member.team_name}`))]
      .map((teamKey) => [teamKey, TEAM_COLORS[teamKey] || groupColorOf(teamKey.split(" ")[0])]));
    circles.forEach((circle) => circle.offsets.forEach((offset) => {
      const member = members.get(offset.memberId);
      member.x = circle.x + offset.x;
      member.y = circle.y + offset.y;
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

    const territoryLayer = element("g", {}, svg);
    teams.forEach((team, teamKey) => {
      // Group opacity, not per-shape opacity, so overlapping circles of one team read as a single wash.
      // Territories take the group's ink, so each group reads as one coloured region; teams show in the rings.
      const wash = element("g", { opacity: 0.3, fill: groupColorOf(team.groupName), filter: "url(#circle-ink)" }, territoryLayer);
      // The team's whole patch plus a swell around each circle gives one irregular region per team.
      element("circle", { cx: team.x, cy: team.y, r: team.radius + TERRITORY_MARGIN / 2 }, wash);
      team.circles.forEach((circle) => element("circle", { cx: circle.x, cy: circle.y, r: circle.radius + TERRITORY_MARGIN }, wash));
    });
    const bubbleLayer = element("g", {}, svg);
    // Team names sit in the middle of their territory, behind the circles, like names on a map;
    // with circles packed tightly there is no free space above a territory for them.
    teams.forEach((team, teamKey) => {
      const label = element("text", {
        class: "circle-territory-label", x: team.x, y: team.y, fill: inkOf.get(teamKey),
        "font-size": Math.max(36, Math.min(90, team.radius / 3)),
      }, bubbleLayer);
      label.textContent = teamKey.replace(" TEAM ", " ");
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
    // In each team, the member with the highest team score (closest to the whole team) gets a seal.
    const teamKeyOf = (member) => `${member.group_name} ${member.team_name}`;
    const teamLeaders = new Map();
    data.members.forEach((member) => {
      const leader = teamLeaders.get(teamKeyOf(member));
      if (member.team_score > 0 && (!leader || member.team_score > leader.team_score)) teamLeaders.set(teamKeyOf(member), member);
    });
    const isTeamLeader = (member) => teamLeaders.get(teamKeyOf(member)) === member;
    const teamScoreText = (member) => `队友平均亲密度 ${Math.round(member.team_score * 100)}%，和 ${member.teammates} 位队友里的 ${member.teammates_known} 位有来往`;

    const nodeElements = new Map();
    data.members.forEach((member) => {
      const group = element("g", { class: "circle-node", "data-member": member.member_pocket_id, tabindex: "0" }, nodeLayer);
      element("circle", { cx: member.x, cy: member.y, r: member.r, fill: inkOf.get(`${member.group_name} ${member.team_name}`) }, group);
      if (member.has_avatar) {
        const inner = member.r - 3;
        retryAvatar(element("image", {
          href: `/api/member-reports/${encodeURIComponent(member.member_pocket_id)}/avatar`,
          x: member.x - inner, y: member.y - inner, width: inner * 2, height: inner * 2,
          "clip-path": "url(#circle-avatar-clip)", preserveAspectRatio: "xMidYMid slice",
        }, group), "href");
      }
      const label = element("text", { x: member.x, y: member.y + member.r + 11 }, group);
      label.textContent = member.name;
      if (isTeamLeader(member)) {
        const seal = element("g", { class: "circle-seal" }, group);
        element("rect", { x: member.x - 22, y: member.y - member.r - 12, width: 44, height: 13, rx: 2 }, seal);
        element("text", { x: member.x, y: member.y - member.r - 2.5 }, seal).textContent = "队内最紧密";
      }
      nodeElements.set(member.member_pocket_id, group);
      const option = document.createElement("option");
      option.value = member.name;
      nameList.appendChild(option);
    });

    // The ink filter is slow to redraw on every pan and zoom (phones lagged), so the territories are
    // painted once into a picture and the picture moves instead. If the browser won't let the
    // picture be read back, the live filtered layer simply stays.
    const paintTerritories = () => {
      const box = territoryLayer.getBBox();
      const margin = 160;
      const area = { x: box.x - margin, y: box.y - margin, w: box.width + margin * 2, h: box.height + margin * 2 };
      const pixelsPerUnit = Math.min(1, TERRITORY_PICTURE_PIXELS / Math.max(area.w, area.h));
      const canvas = document.createElement("canvas");
      canvas.width = Math.round(area.w * pixelsPerUnit);
      canvas.height = Math.round(area.h * pixelsPerUnit);
      const source = new Image();
      source.onload = () => {
        canvas.getContext("2d").drawImage(source, 0, 0, canvas.width, canvas.height);
        let pictureUrl;
        try {
          pictureUrl = canvas.toDataURL("image/png");
        } catch {
          return;
        }
        const picture = element("image", { href: pictureUrl, x: area.x, y: area.y, width: area.w, height: area.h, preserveAspectRatio: "none" });
        svg.replaceChild(picture, territoryLayer);
      };
      source.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(
        `<svg xmlns="${SVG_NS}" width="${canvas.width}" height="${canvas.height}" viewBox="${area.x} ${area.y} ${area.w} ${area.h}">`
        + `<defs>${ink.outerHTML}</defs>${territoryLayer.innerHTML}</svg>`);
    };
    paintTerritories();

    const fullView = fitBox(data.members, 160);
    let view = { ...fullView };
    // Moves batch into one viewBox change per frame, so a fast drag doesn't queue up redraws.
    let frameRequested = false;
    const applyView = () => {
      if (frameRequested) return;
      frameRequested = true;
      requestAnimationFrame(() => {
        frameRequested = false;
        svg.setAttribute("viewBox", `${view.x} ${view.y} ${view.w} ${view.h}`);
      });
    };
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
    // The insets keep the target clear of the panel: a side panel on wide screens, a bottom sheet on phones.
    const showView = (target, rightInset = 0, bottomInset = 0) => {
      const box = svg.getBoundingClientRect();
      const usableWidth = box.width - rightInset;
      const usableHeight = box.height - bottomInset;
      const width = Math.max(MIN_VIEW_WIDTH, target.w, target.h * usableWidth / usableHeight);
      const unitsPerPixel = width / usableWidth;
      view = {
        x: target.x + target.w / 2 - width / 2, y: target.y + target.h / 2 - usableHeight * unitsPerPixel / 2,
        w: box.width * unitsPerPixel, h: box.height * unitsPerPixel,
      };
      applyView();
    };

    // One-sentence stories about each closest member, loaded when a member is opened.
    const storyCache = new Map();
    const showStories = (memberId) => {
      if (!storyCache.has(memberId)) {
        storyCache.set(memberId, fetch(`/api/friend-circles/stories/${encodeURIComponent(memberId)}`)
          .then((response) => (response.ok ? response.json() : {}))
          .catch(() => ({})));
      }
      storyCache.get(memberId).then((stories) => {
        panel.querySelectorAll("[data-story-for]").forEach((line) => {
          line.textContent = stories[line.dataset.storyFor] || "";
        });
      });
    };

    const focus = (memberId) => {
      focusedId = memberId;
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
        return `<li><div class="circle-partner-head"><button type="button" data-member="${escapeHtml(partner.member_pocket_id)}">${escapeHtml(members.get(partner.member_pocket_id).name)}</button>`
          + `<span>${partner.total.toLocaleString()} 次<small>${parts.join(" · ")}</small></span></div>`
          + `<p class="circle-story" data-story-for="${escapeHtml(partner.member_pocket_id)}"></p></li>`;
      });
      panel.innerHTML = `<button type="button" class="circle-panel-close" aria-label="关闭">×</button>`
        + `<h2>${escapeHtml(member.name)}</h2><p class="report-hint">${escapeHtml(`${member.group_name} ${member.team_name}`)}</p>`
        + (member.teammates
          ? `<p class="${isTeamLeader(member) ? "circle-panel-seal" : "report-hint"}">${isTeamLeader(member) ? `${escapeHtml(member.team_name)} 里和全队关系最好的人。` : ""}${teamScoreText(member)}</p>`
          : "")
        + `<button type="button" class="circle-share-button" data-share-card>生成分享卡片</button>`
        + `<h3>最亲近的成员</h3><ol>${partnerRows.join("")}</ol>`
        + `<h3>同一个圈</h3><p>${circleNames.length ? escapeHtml(circleNames.join("、")) : "她和圈里大多数人都没有来往，单独一个人。"}</p>`
        + `<a class="circle-panel-link" href="/report/member/${encodeURIComponent(member.member_pocket_id)}">看她的成员年报 →</a>`;
      panel.hidden = false;
      showStories(memberId);
      const panelPosition = getComputedStyle(panel).position;
      // On upright phones the panel covers the whole screen; behind it the map is brought to the
      // top and zoomed to her circle, so closing the panel shows her circle.
      if (panelPosition === "fixed") {
        svg.scrollIntoView({ block: "start" });
        panel.scrollTop = 0;
      }
      // Zoom to her own circle; a member alone gets some room around her so it doesn't zoom in too far.
      const circleBox = fitBox([{ x: circle.x, y: circle.y, r: circle.radius }], 40);
      const focusWidth = Math.max(circleBox.w, FOCUS_MIN_WIDTH);
      showView({ x: circle.x - focusWidth / 2, y: circle.y - focusWidth / 2, w: focusWidth, h: focusWidth },
               panelPosition === "absolute" ? panel.offsetWidth + 24 : 0);
    };
    const clearFocus = () => {
      svg.classList.remove("is-focused");
      nodeElements.forEach((node) => node.classList.remove("is-selected", "is-partner"));
      linkElements.forEach(({ line }) => line.classList.remove("is-highlighted"));
      panel.hidden = true;
    };

    // Avatar picker: every member by team; a tap jumps to her circle on the map.
    const picker = document.querySelector("#circle-picker");
    // Same order as the member report list: SNH48, GNZ48, BEJ48, then the rest; inside a group,
    // teams follow the letters of the group's name (SNH48: SII, NII, HII, then X), trainees last.
    const teamPosition = (teamKey) => {
      const [groupName, ...teamWords] = teamKey.split(" ");
      const teamName = teamWords.join(" ");
      const groupIndex = PICKER_GROUP_ORDER.indexOf(groupName);
      const letterIndex = groupName.indexOf(teamName.replace(/^TEAM /, "").slice(0, 1));
      const teamIndex = teamName === "预备生" ? groupName.length + 1 : letterIndex >= 0 ? letterIndex : groupName.length;
      return [groupIndex >= 0 ? groupIndex : PICKER_GROUP_ORDER.length, groupName, teamIndex, teamName];
    };
    const comparePositions = (first, second) => {
      for (let index = 0; index < first.length; index += 1) {
        if (first[index] < second[index]) return -1;
        if (first[index] > second[index]) return 1;
      }
      return 0;
    };
    [...new Set(data.members.map(teamKeyOf))]
      .sort((first, second) => comparePositions(teamPosition(first), teamPosition(second)))
      .forEach((teamKey) => {
      const section = document.createElement("section");
      const heading = document.createElement("h3");
      heading.textContent = teamKey;
      heading.style.color = inkOf.get(teamKey);
      section.appendChild(heading);
      data.members.filter((member) => teamKeyOf(member) === teamKey)
        .sort((first, second) => second.team_score - first.team_score)
        .forEach((member) => {
          const button = document.createElement("button");
          button.type = "button";
          button.dataset.member = member.member_pocket_id;
          button.style.setProperty("--ring", inkOf.get(teamKey));
          button.innerHTML = (member.has_avatar
            ? `<img src="/api/member-reports/${encodeURIComponent(member.member_pocket_id)}/avatar" alt="" loading="lazy">`
            : `<span class="circle-picker-initial">${escapeHtml(member.name.slice(0, 1))}</span>`)
            + `<span>${escapeHtml(member.name)}</span>`;
          if (member.has_avatar) retryAvatar(button.querySelector("img"), "src");
          section.appendChild(button);
        });
      picker.appendChild(section);
    });
    picker.addEventListener("click", (event) => {
      const button = event.target.closest("button[data-member]");
      if (!button) return;
      // On a phone held sideways the picker floats over the full-screen map; close it to show the circle.
      document.body.classList.remove("circle-picker-open");
      focus(button.dataset.member);
      if (getComputedStyle(panel).position !== "fixed") svg.scrollIntoView({ behavior: "smooth", block: "center" });
    });
    document.querySelector("[data-picker-toggle]").addEventListener("click", () => {
      document.body.classList.toggle("circle-picker-open");
    });
    // Picking someone with the phone upright and then turning it should still land on her circle.
    let focusedId = null;
    let resizeTimer = 0;
    window.addEventListener("resize", () => {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(() => {
        if (focusedId && !panel.hidden) focus(focusedId);
      }, 200);
    });

    // A share card: her, her five closest members with their stories, and her circle, as one picture.
    const SHARE_WIDTH = 1080;
    const SHARE_PAD = 72;
    const SHARE_PARTNERS = 5;
    const loadImage = (url) => new Promise((resolve) => {
      const image = new Image();
      image.onload = () => resolve(image);
      image.onerror = () => resolve(null);
      image.src = url;
    });
    const drawShareCard = async (memberId) => {
      const member = members.get(memberId);
      const partners = member.partners.filter((partner) => members.has(partner.member_pocket_id)).slice(0, SHARE_PARTNERS);
      const circle = circles.find((candidate) => candidate.memberIds.includes(memberId));
      const circleNames = circle.memberIds.filter((id) => id !== memberId).map((id) => members.get(id).name);
      showStories(memberId);
      const stories = await storyCache.get(memberId);
      const people = [member, ...partners.map((partner) => members.get(partner.member_pocket_id))];
      const pictures = new Map(await Promise.all(people.map(async (person) => [person.member_pocket_id,
        person.has_avatar ? await loadImage(`/api/member-reports/${encodeURIComponent(person.member_pocket_id)}/avatar`) : null])));
      const fontFamily = getComputedStyle(document.body).fontFamily;
      const canvas = document.createElement("canvas");
      const context = canvas.getContext("2d");
      const font = (size, weight = 400) => `${weight} ${size}px ${fontFamily}`;
      const wrapLines = (text, size, width) => {
        context.font = font(size);
        const lines = [];
        let line = "";
        for (const character of text) {
          if (line && context.measureText(line + character).width > width) {
            lines.push(line);
            line = character;
          } else {
            line += character;
          }
        }
        if (line) lines.push(line);
        return lines;
      };
      const textWidth = SHARE_WIDTH - SHARE_PAD * 2;
      const storyX = SHARE_PAD + 96 + 28;
      const rows = partners.map((partner) => {
        const story = stories[partner.member_pocket_id] || "";
        const storyLines = story ? wrapLines(`「${story}」`, 30, SHARE_WIDTH - SHARE_PAD - storyX) : [];
        return { partner, storyLines, height: Math.max(96, 56 + storyLines.length * 44) + 36 };
      });
      const circleLines = wrapLines(circleNames.length ? circleNames.join("、") : "她单独一个人。", 32, textWidth);
      const height = 500 + 80 + rows.reduce((sum, row) => sum + row.height, 0) + 80 + circleLines.length * 48 + 170;
      canvas.width = SHARE_WIDTH;
      canvas.height = height;

      const avatar = (person, centerX, centerY, radius) => {
        context.fillStyle = inkOf.get(teamKeyOf(person));
        context.beginPath();
        context.arc(centerX, centerY, radius, 0, Math.PI * 2);
        context.fill();
        const inner = radius - Math.max(4, radius / 16);
        const picture = pictures.get(person.member_pocket_id);
        context.save();
        context.beginPath();
        context.arc(centerX, centerY, inner, 0, Math.PI * 2);
        context.clip();
        if (picture) {
          context.drawImage(picture, centerX - inner, centerY - inner, inner * 2, inner * 2);
        } else {
          context.fillStyle = "#2b303d";
          context.fillRect(centerX - inner, centerY - inner, inner * 2, inner * 2);
          context.fillStyle = "#f4f1fb";
          context.font = font(Math.round(inner), 700);
          context.textAlign = "center";
          context.textBaseline = "middle";
          context.fillText(person.name.slice(0, 1), centerX, centerY);
        }
        context.restore();
      };
      const write = (text, x, y, size, color, weight = 400, align = "left") => {
        context.font = font(size, weight);
        context.fillStyle = color;
        context.textAlign = align;
        context.textBaseline = "alphabetic";
        context.fillText(text, x, y);
      };

      context.fillStyle = "#1b1c27";
      context.fillRect(0, 0, SHARE_WIDTH, height);
      const glow = context.createRadialGradient(SHARE_WIDTH / 2, 190, 40, SHARE_WIDTH / 2, 190, 520);
      glow.addColorStop(0, `${inkOf.get(teamKeyOf(member))}66`);
      glow.addColorStop(1, "rgba(27, 28, 39, 0)");
      context.fillStyle = glow;
      context.fillRect(0, 0, SHARE_WIDTH, 700);
      write("POCKET48 · 好友圈", SHARE_PAD, 76, 28, "#aab0bf", 600);
      write("2026", SHARE_WIDTH - SHARE_PAD, 76, 28, "#aab0bf", 600, "right");
      avatar(member, SHARE_WIDTH / 2, 230, 110);
      write(`${member.name}的好友圈`, SHARE_WIDTH / 2, 420, 64, "#f4f1fb", 800, "center");
      write(`${member.group_name} ${member.team_name}`, SHARE_WIDTH / 2, 472, 30, inkOf.get(teamKeyOf(member)), 600, "center");

      let y = 580;
      write("最亲近的成员", SHARE_PAD, y, 34, "#ff8bad", 700);
      y += 40;
      rows.forEach(({ partner, storyLines, height: rowHeight }) => {
        const partnerMember = members.get(partner.member_pocket_id);
        avatar(partnerMember, SHARE_PAD + 48, y + 48, 48);
        write(partnerMember.name, storyX, y + 40, 38, "#f4f1fb", 700);
        write(`互动 ${partner.total.toLocaleString()} 次`, SHARE_WIDTH - SHARE_PAD, y + 40, 28, "#aab0bf", 400, "right");
        storyLines.forEach((line, index) => write(line, storyX, y + 92 + index * 44, 30, "#e3deec"));
        y += rowHeight;
      });
      y += 40;
      write("同一个圈", SHARE_PAD, y, 34, "#ff8bad", 700);
      y += 56;
      circleLines.forEach((line) => {
        write(line, SHARE_PAD, y, 32, "#e3deec");
        y += 48;
      });
      context.fillStyle = "#2b303d";
      context.fillRect(SHARE_PAD, height - 130, textWidth, 2);
      write("来自口袋48公开房间留言、弹幕和互相提到的次数", SHARE_PAD, height - 76, 26, "#8a8fa0");
      write("p48.ruokezhang.com/report/circles", SHARE_PAD, height - 36, 26, "#ff8bad", 600);
      return canvas;
    };
    const openShareCard = async (memberId) => {
      const member = members.get(memberId);
      const overlay = document.createElement("div");
      overlay.className = "circle-share-overlay";
      overlay.innerHTML = `<div class="circle-share-sheet"><p class="report-hint">正在生成分享卡片……</p></div>`;
      document.body.appendChild(overlay);
      overlay.addEventListener("click", (event) => {
        if (event.target === overlay || event.target.closest("[data-share-close]")) overlay.remove();
      });
      const canvas = await drawShareCard(memberId);
      const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
      const fileName = `${member.name}的好友圈.png`;
      const file = new File([blob], fileName, { type: "image/png" });
      const canShare = Boolean(navigator.canShare && navigator.canShare({ files: [file] }));
      // The site's content security policy allows data: images but not blob: ones.
      const url = canvas.toDataURL("image/png");
      overlay.querySelector(".circle-share-sheet").innerHTML = `<img src="${url}" alt="${escapeHtml(fileName)}">`
        + `<p class="report-hint">手机上也可以长按图片保存。</p>`
        + `<div class="circle-share-actions"><a download="${escapeHtml(fileName)}" href="${url}">保存图片</a>`
        + (canShare ? `<button type="button" data-share-send>分享</button>` : "")
        + `<button type="button" data-share-close>关闭</button></div>`;
      const sendButton = overlay.querySelector("[data-share-send]");
      if (sendButton) sendButton.addEventListener("click", () => navigator.share({ files: [file] }).catch(() => {}));
    };

    panel.addEventListener("click", (event) => {
      const button = event.target.closest("button");
      if (!button) return;
      if (button.hasAttribute("data-share-card")) openShareCard(focusedId);
      else if (button.classList.contains("circle-panel-close")) clearFocus();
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
    // A double tap or double click zooms to the circle nearest the spot, measured edge to edge.
    const zoomToNearestCircle = (point) => {
      const nearest = circles.reduce((best, circle) => {
        const gap = Math.hypot(circle.x - point.x, circle.y - point.y) - circle.radius;
        return !best || gap < best.gap ? { circle, gap } : best;
      }, null).circle;
      const width = Math.max(nearest.radius * 2 + 80, FOCUS_MIN_WIDTH);
      const panelPosition = panel.hidden ? "" : getComputedStyle(panel).position;
      const sheetOverlap = panelPosition === "fixed"
        ? Math.max(0, svg.getBoundingClientRect().bottom - panel.getBoundingClientRect().top) : 0;
      showView({ x: nearest.x - width / 2, y: nearest.y - width / 2, w: width, h: width },
               panelPosition === "absolute" ? panel.offsetWidth + 24 : 0, sheetOverlap);
    };
    let lastTap = null;
    const release = (event) => {
      pointers.delete(event.pointerId);
      pinchDistance = 0;
      if (event.type === "pointerup" && pointers.size === 0 && travelled < 6) {
        const now = event.timeStamp;
        if (lastTap && now - lastTap.time < 350 && Math.hypot(event.clientX - lastTap.x, event.clientY - lastTap.y) < 30) {
          lastTap = null;
          zoomToNearestCircle(toMapPoint(event.clientX, event.clientY));
          return;
        }
        lastTap = { time: now, x: event.clientX, y: event.clientY };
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
