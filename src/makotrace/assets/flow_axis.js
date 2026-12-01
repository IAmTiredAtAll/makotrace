/* Static call-axis analysis. Browser and development tests use this same code. */
(function (root) {
  "use strict";
  const compare = (a, b) => a < b ? -1 : a > b ? 1 : 0;
  const functionKinds = new Set(["function", "method", "async"]);

  function analyse(nodes, edges, options = {}) {
    const metric = options.metric === "distance" ? "distance" : "chain";
    const old = options.version === "old";
    const excluded = old ? "added" : "removed";
    const ids = nodes.filter(n => functionKinds.has(n.kind) && n.status !== excluded)
      .map(n => n.id).sort(compare);
    const known = new Set(ids);
    const calls = edges.filter(e => !e.dkind && e.confidence === "resolved"
      && e.status !== excluded && known.has(e.source) && known.has(e.target))
      .slice().sort((a, b) => compare(a.id || "", b.id || ""));
    const adjacency = new Map(ids.map(id => [id, []]));
    const reverse = new Map(ids.map(id => [id, []]));
    calls.forEach(e => {
      adjacency.get(e.source).push(e.target);
      reverse.get(e.target).push(e.source);
    });
    for (const map of [adjacency, reverse]) {
      for (const [id, list] of map) map.set(id, [...new Set(list)].sort(compare));
    }

    // Iterative Kosaraju avoids the browser's recursion-depth limit.
    const seen = new Set(), finished = [];
    for (const start of ids) {
      if (seen.has(start)) continue;
      seen.add(start);
      const stack = [{id: start, next: 0}];
      while (stack.length) {
        const frame = stack[stack.length - 1], list = adjacency.get(frame.id);
        if (frame.next < list.length) {
          const next = list[frame.next++];
          if (!seen.has(next)) {seen.add(next); stack.push({id: next, next: 0});}
        } else {finished.push(frame.id); stack.pop();}
      }
    }
    const components = [], nodeComponent = new Map();
    for (let i = finished.length - 1; i >= 0; i--) {
      const start = finished[i];
      if (nodeComponent.has(start)) continue;
      const component = {id: components.length, members: [], cyclic: false, rank: 0};
      const stack = [start]; nodeComponent.set(start, component.id);
      while (stack.length) {
        const id = stack.pop(); component.members.push(id);
        for (const next of reverse.get(id)) {
          if (!nodeComponent.has(next)) {nodeComponent.set(next, component.id); stack.push(next);}
        }
      }
      component.members.sort(compare);
      component.cyclic = component.members.length > 1
        || adjacency.get(start).includes(start);
      components.push(component);
    }
    const dag = components.map(() => new Set());
    const back = components.map(() => new Set());
    const bridges = new Map();
    calls.forEach(e => {
      const a = nodeComponent.get(e.source), b = nodeComponent.get(e.target);
      if (a === b) return;
      dag[a].add(b); back[b].add(a);
      const key = a + ":" + b;
      if (!bridges.has(key)) bridges.set(key, e.id);
    });
    const componentCompare = (a, b) => compare(components[a].members[0], components[b].members[0]);
    const indegree = back.map(list => list.size);
    const queue = components.filter(c => !indegree[c.id]).map(c => c.id).sort(componentCompare);
    const topo = [];
    for (let head = 0; head < queue.length; head++) {
      const id = queue[head]; topo.push(id);
      for (const next of [...dag[id]].sort(componentCompare)) {
        if (--indegree[next] === 0) queue.push(next);
      }
    }
    const score = components.map(() => 1), previous = components.map(() => null);
    for (const id of topo) {
      for (const next of [...dag[id]].sort(componentCompare)) {
        components[next].rank = Math.max(components[next].rank, components[id].rank + 1);
        if (score[id] + 1 > score[next]
          || (score[id] + 1 === score[next] && (previous[next] === null || componentCompare(id, previous[next]) < 0))) {
          score[next] = score[id] + 1; previous[next] = id;
        }
      }
    }
    let path = [], route = [], axisEdges = [];
    if (metric === "chain") {
      const end = components.map(c => c.id).sort((a, b) => score[b] - score[a] || componentCompare(a, b))[0];
      for (let id = end; id !== undefined && id !== null; id = previous[id]) path.push(id);
      path.reverse();
      for (let i = 1; i < path.length; i++) axisEdges.push(bridges.get(path[i-1] + ":" + path[i]));
    } else {
      // Directed graph diameter over reachable pairs, measured in call edges.
      // BFS returns an actual shortest route, including finite routes in cycles.
      let longest = -1;
      for (const start of ids) {
        const q = [start], distance = new Map([[start, 0]]), parent = new Map();
        for (let head = 0; head < q.length; head++) {
          const id = q[head];
          if (distance.get(id) > longest) {
            longest = distance.get(id); route = [];
            for (let p = id; p !== undefined; p = parent.get(p)) route.push(p);
            route.reverse();
          }
          for (const next of adjacency.get(id)) if (!distance.has(next)) {
            distance.set(next, distance.get(id) + 1); parent.set(next, id); q.push(next);
          }
        }
      }
      route.forEach(id => {const c = nodeComponent.get(id); if (path[path.length-1] !== c) path.push(c);});
      for (let i = 1; i < route.length; i++) {
        axisEdges.push(calls.find(e => e.source === route[i-1] && e.target === route[i]).id);
      }
      if (path.length) {
        const levels = new Map([[path[0], 0]]), q = [path[0]];
        for (let head = 0; head < q.length; head++) for (const next of dag[q[head]]) {
          if (!levels.has(next)) {levels.set(next, levels.get(q[head]) + 1); q.push(next);}
        }
        const offset = components[path[0]].rank;
        components.forEach(c => {c.rank = levels.has(c.id) ? levels.get(c.id) : c.rank - offset;});
      }
    }
    const pathSet = new Set(path), related = new Set(), weakGroups = [];
    // Put the main connected region first, then park other trees separately.
    const seeds = path.length ? [path[0], ...components.map(c => c.id)] : components.map(c => c.id);
    for (const start of seeds) {
      if (related.has(start)) continue;
      const group = [], q = [start]; related.add(start);
      for (let head = 0; head < q.length; head++) {
        const id = q[head]; group.push(id);
        for (const next of [...dag[id], ...back[id]]) if (!related.has(next)) {related.add(next); q.push(next);}
      }
      weakGroups.push(group);
    }
    const axisNodes = metric === "distance" ? route.slice()
      : path.flatMap(id => components[id].members);
    const cycleEdges = calls.filter(e => {
      const a=nodeComponent.get(e.source), b=nodeComponent.get(e.target);
      return a===b && pathSet.has(a) && components[a].cyclic;
    }).map(e=>e.id);
    return {metric, version: old ? "old" : "new", components, nodeComponent: Object.fromEntries(nodeComponent),
      path, route, axisNodes, axisEdges, cycleEdges, weakGroups,
      length: metric === "distance" ? route.length : path.length,
      hops: Math.max(0, (metric === "distance" ? route.length : path.length) - 1),
      loopGroups: path.filter(id => components[id].cyclic).length,
      callCount: calls.length, pathSet: [...pathSet]};
  }
  function place(model, nodes, edges) {
    const positions = {}, boxes = [], treeBoxes = [];
    const size = c => {
      const cols = Math.ceil(Math.sqrt(c.members.length));
      return {cols, rows: Math.ceil(c.members.length / cols),
        w: cols * 240 + 20, h: Math.ceil(c.members.length / cols) * 82 + 20};
    };
    const pathSet = new Set(model.path);
    function group(ids, main) {
      const layers = new Map();
      ids.forEach(id => {const rank = model.components[id].rank;
        if (!layers.has(rank)) layers.set(rank, []); layers.get(rank).push(id);});
      const centres = new Map(); let x = 0;
      const ranks = [...layers.keys()].sort((a, b) => a - b);
      for (const rank of ranks) {
        const list = layers.get(rank).sort((a, b) => compare(model.components[a].members[0], model.components[b].members[0]));
        const width = Math.max(...list.map(id => size(model.components[id]).w));
        x += width / 2;
        const axis = main ? list.find(id => pathSet.has(id)) : undefined;
        if (axis !== undefined) centres.set(axis, {x, y: 0});
        const rest = list.filter(id => id !== axis);
        if (main) {
          let above = axis === undefined ? 30 : size(model.components[axis]).h / 2 + 65;
          let below = above;
          rest.forEach((id, i) => {const h = size(model.components[id]).h;
            const y = i % 2 ? -(above + h / 2) : below + h / 2;
            centres.set(id, {x, y}); if (i % 2) above += h + 65; else below += h + 65;
          });
        } else {
          const total = rest.reduce((sum, id) => sum + size(model.components[id]).h + 50, -50);
          let y = -total / 2;
          rest.forEach(id => {const h = size(model.components[id]).h; centres.set(id, {x, y: y + h / 2}); y += h + 50;});
        }
        x += width / 2 + 75;
      }
      const localBoxes = ids.map(id => {const c = model.components[id], p = centres.get(id), s = size(c);
        return {component: id, x1: p.x-s.w/2, y1: p.y-s.h/2, w: s.w, h: s.h, x: p.x, y: p.y};});
      return {centres, localBoxes, x1: Math.min(...localBoxes.map(b => b.x1)),
        x2: Math.max(...localBoxes.map(b => b.x1+b.w)),
        y1: Math.min(...localBoxes.map(b => b.y1)), y2: Math.max(...localBoxes.map(b => b.y1+b.h))};
    }
    let parkingY = 450, parkX = 0, parkY = 0, parkHeight = 0;
    model.weakGroups.forEach((ids, index) => {
      const g = group(ids, index === 0);
      let dx = 0, dy = 0;
      if (index === 0) parkingY = g.y2 + 250;
      else {
        const w = g.x2-g.x1;
        if (parkX && parkX+w > 1100) {parkX=0; parkY+=parkHeight+100; parkHeight=0;}
        dx = parkX - g.x1; dy = parkingY + parkY - g.y1;
        parkX += w+80; parkHeight=Math.max(parkHeight,g.y2-g.y1);
      }
      for (const b of g.localBoxes) {
        const c = model.components[b.component], s = size(c);
        const x = b.x+dx, y = b.y+dy;
        c.members.forEach((id, i) => {
          positions[id] = {x: x + (i % s.cols - (s.cols-1)/2)*240,
            y: y + (Math.floor(i/s.cols)-(s.rows-1)/2)*82};
        });
        boxes.push({...b, x1:b.x1+dx, y1:b.y1+dy, x, y});
      }
      treeBoxes.push({x1:g.x1+dx, y1:g.y1+dy, w:g.x2-g.x1, h:g.y2-g.y1, main:index===0});
    });
    const neighbours = new Map();
    edges.forEach(e => {
      for (const [a,b] of [[e.source,e.target],[e.target,e.source]]) {
        if (!neighbours.has(a)) neighbours.set(a, []); neighbours.get(a).push(b);
      }
    });
    const occupied = Object.values(positions).map(p => ({x:p.x,y:p.y}));
    let detached = 0;
    nodes.filter(n => !positions[n.id]).forEach(n => {
      const anchorId = positions[n.owner] ? n.owner : (neighbours.get(n.id)||[]).find(id=>positions[id]);
      const anchor = positions[anchorId]; let p;
      if (anchor) {
        for (let slot=0; slot<2000; slot++) {
          const side=slot%2?-1:1, row=Math.floor(slot/2)%8, column=Math.floor(slot/16)+1;
          const offsets=[0,1,-1,2,-2,3,-3,4];
          const candidate={x:anchor.x+offsets[row]*280,y:anchor.y+side*column*130};
          if (!occupied.some(o=>Math.abs(o.x-candidate.x)<250 && Math.abs(o.y-candidate.y)<72)) {p=candidate;break;}
        }
      }
      if (!p) {p={x:(detached%4)*280,y:parkingY+parkY+parkHeight+150+Math.floor(detached/4)*100};detached++;}
      positions[n.id]=p;occupied.push(p);
    });
    return {positions, boxes, treeBoxes};
  }
  const api = {analyse, place};
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.MakoFlowAxis = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
