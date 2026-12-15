#!/usr/bin/env node
/**
 * 通用接口冒烟测试模板。
 * 用法：BASE=http://127.0.0.1:8899 TOKEN=xxx node qa_smoke.js
 * 按项目实际 API 修改 CASES 数组；断言失败时 process.exit(1)。
 */
'use strict';

const BASE = process.env.BASE || 'http://127.0.0.1:8899';
const TOKEN = process.env.TOKEN || '';
const OWNER_TOKEN = process.env.OWNER_TOKEN || '';

// { name, method, path, body, token, expect: {status, noFields:[], fields:[]} }
const CASES = [
  // 登录
  { name: 'login ok', method: 'POST', path: '/api/erp/login',
    body: { username: 'admin', password: 'boss888' }, token: '',
    expect: { status: 200, fields: ['token'] } },
  { name: 'login bad', method: 'POST', path: '/api/erp/login',
    body: { username: 'admin', password: 'wrong' }, token: '', expect: { status: 401 } },
  // 受保护接口
  { name: 'summary', method: 'GET', path: '/api/erp/summary',
    token: TOKEN, expect: { status: 200, noNaN: true } },
  { name: 'projects list', method: 'GET', path: '/api/erp/projects',
    token: TOKEN, expect: { status: 200 } },
  // 越权：低权限 token 访问内部接口
  { name: 'owner denied', method: 'GET', path: '/api/erp/summary',
    token: OWNER_TOKEN, expect: { status: 403 } },
  // 未登录
  { name: 'no token denied', method: 'GET', path: '/api/erp/summary',
    token: '', expect: { status: 401 } },
];

async function call(c) {
  const headers = { 'Content-Type': 'application/json' };
  if (c.token) headers['Authorization'] = 'Bearer ' + c.token;
  const res = await fetch(BASE + c.path, {
    method: c.method,
    headers,
    body: c.body ? JSON.stringify(c.body) : undefined,
  });
  let data = null;
  try { data = await res.json(); } catch (_) { /* 非 JSON 响应 */ }
  return { status: res.status, data };
}

function checkText(s, c) {
  const problems = [];
  if (c.expect.status && s.status !== c.expect.status) {
    problems.push(`status ${s.status} != ${c.expect.status}`);
  }
  const txt = JSON.stringify(s.data || {});
  if (c.expect.noNaN && /NaN|null|undefined/.test(txt)) problems.push('NaN/null/undefined in body');
  (c.expect.noFields || []).forEach(f => {
    if (txt.includes(f)) problems.push(`leaked field: ${f}`);
  });
  return problems;
}

(async () => {
  let pass = 0, fail = 0;
  for (const c of CASES) {
    let problems = [];
    try { problems = checkText(await call(c), c); }
    catch (e) { problems.push('request error: ' + e.message); }
    if (problems.length) { fail++; console.log(`FAIL  ${c.name}: ${problems.join('; ')}`); }
    else { pass++; console.log(`PASS  ${c.name}`); }
  }
  console.log(`\n结果：${pass}/${CASES.length} PASS，${fail} FAIL`);
  process.exit(fail ? 1 : 0);
})();
