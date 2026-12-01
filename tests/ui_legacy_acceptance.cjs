const pw = require(process.env.PLAYWRIGHT_MODULE || 'playwright-core');
const { pathToFileURL } = require('url');
const path = require('path');
const fs = require('fs');

const results = [];
function record(page, step, expected, actual, pass, note = '') {
  results.push({ page, step, expected, actual, pass, note });
  console.log(`${pass ? 'PASS' : 'FAIL'} [${page}] ${step} | expected=${expected} | actual=${actual}${note ? ' | ' + note : ''}`);
}

async function newPage(browser, file) {
  const page = await browser.newPage({ viewport: { width: 1400, height: 900 } });
  const errors = [];
  page.on('pageerror', err => errors.push(String(err)));
  page.on('console', msg => { if (msg.type() === 'error') errors.push('console: ' + msg.text()); });
  await page.goto(pathToFileURL(path.resolve(file)).href);
  await page.waitForSelector('#cy canvas', { timeout: 15000 });
  await page.locator('#layout').selectOption('forest');
  await page.waitForTimeout(900);
  return { page, errors };
}

async function cyEval(page, fn, arg) {
  return page.evaluate(({ body, arg }) => {
    const cy = window.cy._cyreg.cy;
    return (new Function('cy', 'arg', body))(cy, arg);
  }, { body: fn.toString().replace(/^[^{]*\{|\}$/g, ''), arg });
}

async function visibility(page, selector) {
  return page.evaluate(sel => {
    const cy = window.cy._cyreg.cy;
    const all = cy.elements(sel);
    return { total: all.length, visible: all.filter(e => e.visible()).length };
  }, selector);
}

async function pointOfNode(page, id) {
  // The flow view starts at the spine, so side branches may be off-screen.
  // Navigate to the target before testing a physical pointer interaction.
  await page.evaluate(nodeId => {
    const cy=window.cy._cyreg.cy, node=cy.$id(nodeId), p=node.renderedPosition();
    if(p.x<20||p.y<20||p.x>cy.width()-20||p.y>cy.height()-20) {
      cy.fit(node.closedNeighborhood().filter(e=>e.visible()),60);
      cy.zoom(Math.min(1.4,cy.zoom()));cy.center(node);
    }
  },id);
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  return page.evaluate(nodeId => {
    const cy = window.cy._cyreg.cy;
    const node = cy.$id(nodeId);
    const box = document.getElementById('cy').getBoundingClientRect();
    const pos = node.renderedPosition();
    return { x: box.x + pos.x, y: box.y + pos.y };
  }, id);
}

async function pointOfEdge(page, id) {
  return page.evaluate(edgeId => {
    const cy = window.cy._cyreg.cy;
    const edge = cy.$id(edgeId);
    const box = document.getElementById('cy').getBoundingClientRect();
    const pos = edge.renderedMidpoint();
    return { x: box.x + pos.x, y: box.y + pos.y };
  }, id);
}

async function pointsOnEdge(page, id) {
  return page.evaluate(edgeId => {
    const cy = window.cy._cyreg.cy;
    const edge = cy.$id(edgeId);
    const box = document.getElementById('cy').getBoundingClientRect();
    const s = edge.renderedSourceEndpoint();
    const t = edge.renderedTargetEndpoint();
    return [0.5, 0.35, 0.65, 0.25, 0.75].map(f => ({
      x: box.x + s.x + (t.x - s.x) * f,
      y: box.y + s.y + (t.y - s.y) * f,
    }));
  }, id);
}

async function hoverEdge(page, id, phrase) {
  let tip = await tooltip(page);
  for (const point of await pointsOnEdge(page, id)) {
    tip = await hoverPoint(page, point);
    if (tip.display === 'block' && tip.text.includes(phrase)) break;
  }
  return tip;
}

async function tooltip(page) {
  return page.locator('#tip').evaluate(el => ({
    display: getComputedStyle(el).display,
    text: el.innerText,
  }));
}

async function hoverPoint(page, point) {
  for (const [dx, dy] of [[0, 0], [0, 2], [0, -2], [2, 0], [-2, 0], [3, 3], [-3, -3]]) {
    await page.mouse.move(point.x + dx, point.y + dy);
    await page.waitForTimeout(180);
    const tip = await tooltip(page);
    if (tip.display === 'block' && tip.text) return tip;
  }
  return await tooltip(page);
}

async function clickAt(page, point) {
  await page.mouse.click(point.x, point.y);
  await page.waitForTimeout(250);
}

async function clickNode(page, id) {
  const point = await pointOfNode(page, id);
  await clickAt(page, point);
  return point;
}

async function focusState(page) {
  return page.evaluate(() => {
    const cy = window.cy._cyreg.cy;
    return {
      focusedNodes: cy.nodes('.focus').length,
      focusedEdges: cy.edges('.focus').length,
      faded: cy.elements('.faded').length,
    };
  });
}

async function runSingle(browser) {
  const pageName = 'single';
  const { page, errors } = await newPage(browser, 'output/acceptance-single.html');
  const meta = await page.locator('#meta').innerText();
  const legend = await page.locator('#legend').innerText();
  record(pageName, '加载页面', '无 pageerror / console error', `errors=${errors.length}`, errors.length === 0, errors.join('; '));
  record(pageName, 'meta 文案', '包含 3 个文件 / 9 函数 / 17 调用边 / 确定 5 / 可能 2 / 未定 10',
    meta, meta.includes('3 个文件') && meta.includes('9 函数') && meta.includes('17 调用边')
      && meta.includes('确定 5') && meta.includes('可能 2') && meta.includes('未定 10'));
  record(pageName, '图例', '包含函数 / 未定目标 / 已识别条件', legend.replace(/\n/g, ' / '),
    legend.includes('函数') && legend.includes('未定目标') && legend.includes('已识别条件'));

  const counts = await page.evaluate(() => {
    const cy = window.cy._cyreg.cy;
    return { nodes: cy.nodes().length, edges: cy.edges().length, ghosts: cy.nodes('[kind="ghost"]').length };
  });
  record(pageName, '元素数量', '10 ghost / 53 节点 / 57 边',
    `${counts.ghosts} ghost / ${counts.nodes} 节点 / ${counts.edges} 边`,
    counts.ghosts === 10 && counts.nodes === 53 && counts.edges === 57);

  record(pageName, '幽灵默认隐藏', 'visible=0', JSON.stringify(await visibility(page, 'node[kind="ghost"]')),
    (await visibility(page, 'node[kind="ghost"]')).visible === 0);
  record(pageName, '数据流默认隐藏', 'visible=0', JSON.stringify(await visibility(page, 'node[kind="param"],node[kind="var"],node[kind="attr"],node[kind="ret"]')),
    (await visibility(page, 'node[kind="param"],node[kind="var"],node[kind="attr"],node[kind="ret"]')).visible === 0);

  await page.locator('#ghostToggle').click();
  await page.waitForTimeout(400);
  const ghostShown = await visibility(page, 'node[kind="ghost"]');
  const ghostEdgeShown = await visibility(page, 'edge[target ^= "ghost:"]');
  await page.screenshot({ path: 'output/acceptance-single-ghost.png' });
  record(pageName, '打开幽灵开关', 'ghost 节点和入边可见', `节点 ${ghostShown.visible}/${ghostShown.total}, 边 ${ghostEdgeShown.visible}/${ghostEdgeShown.total}`,
    ghostShown.visible > 0 && ghostEdgeShown.visible > 0);

  const ghostId = await page.evaluate(() => window.cy._cyreg.cy.nodes('[kind="ghost"]').filter(n => n.visible())[0].id());
  const ghostTip = await hoverPoint(page, await pointOfNode(page, ghostId));
  record(pageName, '悬停幽灵节点', 'tooltip 含“未定目标”和未定调用数，不出现 undefined',
    ghostTip.display + ' / ' + ghostTip.text.replace(/\n/g, ' | '),
    ghostTip.display === 'block' && ghostTip.text.includes('未定目标')
      && ghostTip.text.includes('未定调用') && !ghostTip.text.includes('undefined'));

  await page.locator('#ghostToggle').click();
  await page.waitForTimeout(300);
  record(pageName, '关闭幽灵开关', 'visible=0', JSON.stringify(await visibility(page, 'node[kind="ghost"]')),
    (await visibility(page, 'node[kind="ghost"]')).visible === 0);

  await page.locator('#dataToggle').click();
  await page.waitForTimeout(300);
  await page.locator('#fitBtn').click();
  await page.waitForTimeout(500);
  const dataNodesShown = await visibility(page, 'node[kind="param"],node[kind="var"],node[kind="attr"],node[kind="ret"]');
  const dataEdgesShown = await visibility(page, 'edge[dkind]');
  await page.screenshot({ path: 'output/acceptance-single-data.png' });
  record(pageName, '打开数据流开关', '数据节点和数据边可见', `节点 ${dataNodesShown.visible}/${dataNodesShown.total}, 边 ${dataEdgesShown.visible}/${dataEdgesShown.total}`,
    dataNodesShown.visible > 0 && dataEdgesShown.visible > 0);

  const dataEdgeId = await page.evaluate(() => window.cy._cyreg.cy.edges('[dkind]').filter(e => e.visible())[0].id());
  const dataTip = await hoverEdge(page, dataEdgeId, '表达式');
  record(pageName, '悬停数据边', 'tooltip 含“表达式”和“行号”',
    dataTip.display + ' / ' + dataTip.text.replace(/\n/g, ' | '),
    dataTip.display === 'block' && dataTip.text.includes('表达式') && dataTip.text.includes('行号'));

  await page.locator('#dataToggle').click();
  await page.waitForTimeout(300);
  record(pageName, '关闭数据流开关', 'visible=0', JSON.stringify(await visibility(page, 'edge[dkind]')),
    (await visibility(page, 'edge[dkind]')).visible === 0);

  const nodeId = await page.evaluate(() => window.cy._cyreg.cy.nodes().filter(n => n.visible() && n.data('kind') === 'function')[0].id());
  const nodeTip = await hoverPoint(page, await pointOfNode(page, nodeId));
  record(pageName, '悬停函数节点', 'tooltip 含参数 / 控制结构 / 位置',
    nodeTip.display + ' / ' + nodeTip.text.replace(/\n/g, ' | '),
    nodeTip.display === 'block' && nodeTip.text.includes('参数') && nodeTip.text.includes('控制结构') && nodeTip.text.includes('位置'));

  await clickNode(page, nodeId);
  const focused = await focusState(page);
  await page.screenshot({ path: 'output/acceptance-single-click.png' });
  record(pageName, '点击函数节点', '上下游高亮、其余 faded', JSON.stringify(focused),
    focused.focusedNodes > 0 && focused.faded > 0);

  const canvasBox = await page.locator('#cy').boundingBox();
  await clickAt(page, { x: canvasBox.x + 5, y: canvasBox.y + 5 });
  const cleared = await focusState(page);
  record(pageName, '点击空白', 'faded/focus 清零', JSON.stringify(cleared), cleared.faded === 0 && cleared.focusedNodes === 0);

  const edgeId = await page.evaluate(() => window.cy._cyreg.cy.edges().filter(e => e.visible() && e.data('confidence') === 'resolved')[0].id());
  const edgeTip = await hoverEdge(page, edgeId, '可信度');
  record(pageName, '悬停普通调用边', 'tooltip 含可信度 / 实参 / 行号',
    edgeTip.display + ' / ' + edgeTip.text.replace(/\n/g, ' | '),
    edgeTip.display === 'block' && edgeTip.text.includes('可信度') && edgeTip.text.includes('实参') && edgeTip.text.includes('行号'));

  const zoomBefore = await page.evaluate(() => window.cy._cyreg.cy.zoom());
  await page.locator('#fitBtn').click();
  await page.waitForTimeout(400);
  await page.locator('#resetBtn').click();
  await page.waitForTimeout(400);
  const zoomAfter = await page.evaluate(() => window.cy._cyreg.cy.zoom());
  record(pageName, '适配 / 重置按钮', '点击无报错，zoom 为数字', `before=${zoomBefore.toFixed(3)} after=${zoomAfter.toFixed(3)}`,
    typeof zoomAfter === 'number' && Number.isFinite(zoomAfter) && errors.length === 0);

  record(pageName, '全程错误', '无 pageerror / console error', `errors=${errors.length}`, errors.length === 0, errors.join('; '));
  await page.close();
}

async function runNotes(browser) {
  const pageName = 'notes';
  const { page, errors } = await newPage(browser, 'output/crystal-knowledge-notes-modern.html');
  const meta = await page.locator('#meta').innerText();
  record(pageName, '加载页面', '无 pageerror / console error', `errors=${errors.length}`, errors.length === 0, errors.join('; '));
  record(pageName, 'meta 文案', '75 函数 / 249 调用边 / 已识别条件 59', meta,
    meta.includes('75 函数') && meta.includes('249 调用边') && meta.includes('已识别条件 59'));

  const cond = await page.evaluate(() => {
    const cy = window.cy._cyreg.cy;
    return cy.edges('[?conditional]').map(e => e.data());
  });
  record(pageName, '条件边数量', '59', cond.length, cond.length === 59);
  const target = cond.find(e => e.lineno === 661);
  record(pageName, 'L661 条件边', '存在且 target_raw 为 canvasArea.value?.getBoundingClientRect',
    target ? `${target.target_raw} / ${target.condition}` : 'missing',
    !!target && target.target_raw === 'canvasArea.value?.getBoundingClientRect');

  await page.locator('#ghostToggle').click();
  await page.waitForTimeout(400);
  await page.locator('#fitBtn').click();
  await page.waitForTimeout(500);
  const edgeId = await page.evaluate(() => {
    const cy = window.cy._cyreg.cy;
    return cy.edges('[?conditional]').filter(e => e.data('lineno') === 661)[0].id();
  });
  // 该边目标 ghost 节点较大，沿边多取几个点；命中节点时继续找 edge
  const tip = await hoverEdge(page, edgeId, '执行条件');
  await page.screenshot({ path: 'output/acceptance-notes-conditional.png' });
  record(pageName, '悬停 L661 条件边', 'tooltip 含执行条件 / canvasArea.value / L661',
    tip.display + ' / ' + tip.text.replace(/\n/g, ' | '),
    tip.display === 'block' && tip.text.includes('执行条件')
      && tip.text.includes('canvasArea.value') && tip.text.includes('L661'));

  const ghostShown = await visibility(page, 'node[kind="ghost"]');
  record(pageName, '打开幽灵开关', 'ghost 可见', JSON.stringify(ghostShown), ghostShown.visible > 0);
  record(pageName, '全程错误', '无 pageerror / console error', `errors=${errors.length}`, errors.length === 0, errors.join('; '));
  await page.close();
}

async function runDiff(browser) {
  const pageName = 'diff';
  const { page, errors } = await newPage(browser, 'output/acceptance-diff.html');
  const meta = await page.locator('#meta').innerText();
  const legend = await page.locator('#legend').innerText();
  record(pageName, '加载页面', '无 pageerror / console error', `errors=${errors.length}`, errors.length === 0, errors.join('; '));
  record(pageName, 'meta 文案', '对比 v1 → v2', meta, meta.includes('对比') && meta.includes('v1') && meta.includes('v2'));
  record(pageName, 'Diff 图例', '新增 / 修改 / 删除 / 未变化', legend.replace(/\n/g, ' / '),
    ['新增', '修改', '删除', '未变化'].every(s => legend.includes(s)));

  const state = await page.evaluate(() => {
    const cy = window.cy._cyreg.cy;
    const count = s => cy.elements(s).length;
    const style = s => {
      const n = cy.nodes(`[status="${s}"]`)[0];
      return n ? [n.style('background-color'), n.style('border-style')] : null;
    };
    return {
      addedNodes: count('node[status="added"]'), modifiedNodes: count('node[status="modified"]'),
      removedNodes: count('node[status="removed"]'), addedEdges: count('edge[status="added"]'),
      removedEdges: count('edge[status="removed"]'),
      addedStyle: style('added'), modifiedStyle: style('modified'), removedStyle: style('removed'),
      removedIds: cy.nodes('[status="removed"]').map(n => n.id()),
    };
  });
  record(pageName, '状态计数', 'added=13 / modified=8 / removed=12 / addedEdges=33 / removedEdges=26',
    JSON.stringify(state), state.addedNodes === 13 && state.modifiedNodes === 8 && state.removedNodes === 12
      && state.addedEdges === 33 && state.removedEdges === 26);
  record(pageName, '颜色与线型', '新增绿 / 修改黄 / 删除红且虚线',
    JSON.stringify({ added: state.addedStyle, modified: state.modifiedStyle, removed: state.removedStyle }),
    state.addedStyle[0].includes('220,252,231') && state.modifiedStyle[0].includes('254,249,195')
      && state.removedStyle[0].includes('254,226,226') && state.removedStyle[1] === 'dashed');
  record(pageName, '删除节点保留', 'UserService.add_user / _parse_int',
    state.removedIds.join(', '),
    ['app.py::UserService.add_user', 'app.py::_parse_int'].every(id => state.removedIds.includes(id)));

  const addedNodeId = await page.evaluate(() => window.cy._cyreg.cy.nodes('[status="added"]').filter(n => n.visible() && n.data('kind') !== 'ghost')[0].id());
  const addedTip = await hoverPoint(page, await pointOfNode(page, addedNodeId));
  record(pageName, '悬停新增节点', 'tooltip 含变更：新增',
    addedTip.display + ' / ' + addedTip.text.replace(/\n/g, ' | '),
    addedTip.display === 'block' && addedTip.text.includes('变更：新增'));

  const removedNodeId = await page.evaluate(() => window.cy._cyreg.cy.nodes('[status="removed"]').filter(n => n.visible() && n.data('kind') !== 'ghost')[0].id());
  const removedTip = await hoverPoint(page, await pointOfNode(page, removedNodeId));
  record(pageName, '悬停删除节点', 'tooltip 含变更：删除',
    removedTip.display + ' / ' + removedTip.text.replace(/\n/g, ' | '),
    removedTip.display === 'block' && removedTip.text.includes('变更：删除'));

  await clickNode(page, addedNodeId);
  const focused = await focusState(page);
  await page.screenshot({ path: 'output/acceptance-diff-click.png' });
  record(pageName, '点击新增节点', '上下游高亮、其余 faded', JSON.stringify(focused),
    focused.focusedNodes > 0 && focused.faded > 0);

  await page.locator('#dataToggle').click();
  await page.waitForTimeout(300);
  await page.locator('#fitBtn').click();
  await page.waitForTimeout(500);
  const dataShown = await visibility(page, 'edge[dkind]');
  const dataEdgeId = await page.evaluate(() => window.cy._cyreg.cy.edges('[dkind]').filter(e => e.visible())[0].id());
  const dataTip = await hoverEdge(page, dataEdgeId, '表达式');
  await page.screenshot({ path: 'output/acceptance-diff-data.png' });
  record(pageName, 'Diff 数据流开关 + 悬停', '数据边可见且 tooltip 含表达式 / 行号',
    `visible=${dataShown.visible} / ${dataTip.text.replace(/\n/g, ' | ')}`,
    dataShown.visible > 0 && dataTip.display === 'block' && dataTip.text.includes('表达式') && dataTip.text.includes('行号'));

  const endpointsOk = await page.evaluate(() => {
    const cy = window.cy._cyreg.cy;
    const ids = new Set(cy.elements().map(e => e.id()));
    return cy.edges().every(e => ids.has(e.source().id()) && ids.has(e.target().id()));
  });
  record(pageName, '所有边端点存在', 'true', String(endpointsOk), endpointsOk);
  record(pageName, '全程错误', '无 pageerror / console error', `errors=${errors.length}`, errors.length === 0, errors.join('; '));
  await page.close();
}

(async () => {
  const browser = await pw.chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge', headless: true });
  try {
    await runSingle(browser);
    await runNotes(browser);
    await runDiff(browser);
  } finally {
    await browser.close();
  }
  const failed = results.filter(r => !r.pass);
  fs.writeFileSync('docs/acceptance/ui-20261119/legacy-report.json', JSON.stringify({ total: results.length, failed: failed.length, results }, null, 2));
  console.log(`\nTOTAL ${results.length} · PASS ${results.length - failed.length} · FAIL ${failed.length}`);
  process.exit(failed.length ? 1 : 0);
})();
