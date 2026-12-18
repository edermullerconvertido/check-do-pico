/* Check do Pico: banco de cadastros e painel de administracao (Cloudflare Worker + D1)
   Ligacao: DB (banco D1). Segredos: SENHA_PAINEL (entrar no painel) e CHAVE_VERT (o Vert mandar cadastros). */
const SITES = ['https://checkdopico.com.br', 'https://www.checkdopico.com.br'];
const te = new TextEncoder();
const json = (d, s = 200, h = {}) => new Response(JSON.stringify(d), {status: s, headers: {'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store', ...h}});
const hex = (b) => [...new Uint8Array(b)].map((x) => x.toString(16).padStart(2, '0')).join('');
const assina = async (chave, txt) => hex(await crypto.subtle.sign('HMAC', await crypto.subtle.importKey('raw', te.encode(chave), {name: 'HMAC', hash: 'SHA-256'}, false, ['sign']), te.encode(txt)));
const igual = async (a, b) => { const [x, y] = await Promise.all([a, b].map((t) => assina('comparar', String(t)))); let d = 0; for (let i = 0; i < x.length; i++) d |= x.charCodeAt(i) ^ y.charCodeAt(i); return d === 0; };
const corta = (v, n) => String(v ?? '').replace(/[\u0000-\u001f]/g, ' ').trim().slice(0, n);
const limpaEmail = (v) => corta(v, 160).toLowerCase();
const emailOk = (e) => /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(e);

let pronto;
const prepara = (env) => pronto ??= (async () => {
  await env.DB.batch([
    env.DB.prepare(`CREATE TABLE IF NOT EXISTS leads (id INTEGER PRIMARY KEY AUTOINCREMENT, nome TEXT NOT NULL, email TEXT NOT NULL UNIQUE, telefone TEXT NOT NULL DEFAULT '', cidade TEXT NOT NULL DEFAULT '', estado TEXT NOT NULL DEFAULT '', pico TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'ativo', origem TEXT NOT NULL DEFAULT 'painel', criado TEXT NOT NULL, ultimo TEXT, acessos INTEGER NOT NULL DEFAULT 0)`),
    env.DB.prepare(`CREATE TABLE IF NOT EXISTS limites (chave TEXT PRIMARY KEY, n INTEGER NOT NULL, ate INTEGER NOT NULL)`),
    env.DB.prepare(`CREATE TABLE IF NOT EXISTS ajustes (nome TEXT PRIMARY KEY, valor TEXT NOT NULL)`),
    env.DB.prepare(`INSERT OR IGNORE INTO ajustes VALUES ('chave', ?)`).bind(hex(crypto.getRandomValues(new Uint8Array(32)))),
  ]);
  return (await env.DB.prepare(`SELECT valor FROM ajustes WHERE nome = 'chave'`).first()).valor;
})().catch((e) => { pronto = null; throw e; });

/* no maximo `max` tentativas por janela; devolve true quando passou do limite */
const passou = async (env, chave, max, seg) => {
  const t = Math.floor(Date.now() / 1000);
  const r = await env.DB.prepare(`INSERT INTO limites VALUES (?1, 1, ?2) ON CONFLICT(chave) DO UPDATE SET n = CASE WHEN ate < ?3 THEN 1 ELSE n + 1 END, ate = CASE WHEN ate < ?3 THEN ?2 ELSE ate END RETURNING n`).bind(chave, t + seg, t).first();
  if (Math.random() < .02) await env.DB.prepare(`DELETE FROM limites WHERE ate < ?`).bind(t).run();
  return r.n > max;
};
const grava = (env, d, origem) => {
  const l = {nome: corta(d.nome, 120), email: limpaEmail(d.email), telefone: corta(d.telefone, 40), cidade: corta(d.cidade, 80), estado: corta(d.estado, 40), pico: corta(d.pico, 120)};
  if (!l.nome || !emailOk(l.email)) return null;
  /* quem ja existe mantem o status e so ganha os campos preenchidos */
  return env.DB.prepare(`INSERT INTO leads (nome, email, telefone, cidade, estado, pico, origem, criado) VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(email) DO UPDATE SET nome = excluded.nome, telefone = COALESCE(NULLIF(excluded.telefone, ''), telefone), cidade = COALESCE(NULLIF(excluded.cidade, ''), cidade), estado = COALESCE(NULLIF(excluded.estado, ''), estado), pico = COALESCE(NULLIF(excluded.pico, ''), pico)`).bind(l.nome, l.email, l.telefone, l.cidade, l.estado, l.pico, origem, new Date().toISOString());
};
const ehJson = (req) => (req.headers.get('content-type') || '').includes('application/json');
const corpo = async (req) => { const t = await req.text(); if (t.length > 900000) throw new Error('grande'); const d = JSON.parse(t); if (!d || typeof d !== 'object') throw new Error('invalido'); return d; };

/* ---------- o site pergunta ---------- */
const doSite = async (req, env, url, chave) => {
  const de = req.headers.get('origin') || '', cors = SITES.includes(de) ? {'access-control-allow-origin': de, 'access-control-allow-headers': 'content-type', 'access-control-allow-methods': 'POST', 'vary': 'origin'} : {};
  if (req.method === 'OPTIONS') return new Response(null, {status: 204, headers: cors});
  if (req.method !== 'POST' || !SITES.includes(de)) return json({erro: 'nao permitido'}, 403, cors);
  const ip = req.headers.get('cf-connecting-ip') || '?', d = await corpo(req);
  if (url.pathname === '/api/entrar') {
    if (await passou(env, 'entrar:' + ip, 10, 600)) return json({erro: 'Muitas tentativas. Espere 10 minutos.'}, 429, cors);
    const l = await env.DB.prepare(`UPDATE leads SET ultimo = ?, acessos = acessos + 1 WHERE email = ? AND status = 'ativo' RETURNING id`).bind(new Date().toISOString(), limpaEmail(d.email)).first();
    return json(l ? {ok: true, passe: l.id + '.' + await assina(chave, 'passe:' + l.id)} : {ok: false}, 200, cors);
  }
  if (url.pathname === '/api/conferir') {
    const [id, a] = corta(d.passe, 120).split('.');
    if (!/^\d+$/.test(id) || !a || !await igual(a, await assina(chave, 'passe:' + id))) return json({ok: false}, 200, cors);
    const l = await env.DB.prepare(`UPDATE leads SET ultimo = ?, acessos = acessos + 1 WHERE id = ? AND status = 'ativo' RETURNING id`).bind(new Date().toISOString(), +id).first();
    return json({ok: !!l}, 200, cors);
  }
  return json({erro: 'nao existe'}, 404, cors);
};

/* ---------- o painel ---------- */
const DIA = 86400;
const logado = async (req, env, chave) => { const c = /(?:^|;\s*)__Host-painel=(\d+)\.([0-9a-f]{64})/.exec(req.headers.get('cookie') || ''); return !!c && +c[1] > Date.now() / 1000 && igual(c[2], await assina(chave + env.SENHA_PAINEL, 'painel:' + c[1])); };
const doPainel = async (req, env, url, chave) => {
  const p = url.pathname, m = req.method;
  /* so aceita gravacao vinda do proprio painel */
  if (m !== 'GET' && (req.headers.get('origin') !== url.origin || !ehJson(req))) return json({erro: 'nao permitido'}, 403);
  if (p === '/painel/entrar' && m === 'POST') {
    if (!env.SENHA_PAINEL || env.SENHA_PAINEL.length < 12) return json({erro: 'Falta definir a SENHA_PAINEL na Cloudflare, com 12 caracteres ou mais.'}, 503);
    if (await passou(env, 'painel:' + (req.headers.get('cf-connecting-ip') || '?'), 6, 900)) return json({erro: 'Muitas tentativas. Espere 15 minutos.'}, 429);
    if (!await igual((await corpo(req)).senha, env.SENHA_PAINEL)) return json({erro: 'Senha errada.'}, 401);
    const ate = Math.floor(Date.now() / 1000) + 7 * DIA;
    return json({ok: true}, 200, {'set-cookie': `__Host-painel=${ate}.${await assina(chave + env.SENHA_PAINEL, 'painel:' + ate)}; Path=/; Max-Age=${7 * DIA}; HttpOnly; Secure; SameSite=Strict`});
  }
  if (p === '/painel/sair' && m === 'POST') return json({ok: true}, 200, {'set-cookie': '__Host-painel=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Strict'});
  if (!env.SENHA_PAINEL || !await logado(req, env, chave)) return json({erro: 'Entre de novo.'}, 401);
  if (p === '/painel/leads' && m === 'GET') {
    const b = '%' + corta(url.searchParams.get('b'), 80).replace(/[\\%_]/g, '\\$&') + '%', s = corta(url.searchParams.get('s'), 12), pg = Math.max(0, parseInt(url.searchParams.get('p')) || 0), tudo = url.searchParams.has('tudo');
    const onde = `WHERE (nome LIKE ?1 ESCAPE '\\' OR email LIKE ?1 ESCAPE '\\' OR telefone LIKE ?1 ESCAPE '\\' OR cidade LIKE ?1 ESCAPE '\\' OR pico LIKE ?1 ESCAPE '\\') AND (?2 = '' OR status = ?2)`;
    const [l, n, t] = await env.DB.batch([
      env.DB.prepare(`SELECT * FROM leads ${onde} ORDER BY id DESC LIMIT ?3 OFFSET ?4`).bind(b, s, tudo ? 50000 : 50, tudo ? 0 : pg * 50),
      env.DB.prepare(`SELECT COUNT(*) n FROM leads ${onde}`).bind(b, s),
      env.DB.prepare(`SELECT COUNT(*) total, COALESCE(SUM(status = 'ativo'), 0) ativos, COALESCE(SUM(status = 'bloqueado'), 0) bloqueados, COALESCE(SUM(criado >= ?), 0) semana FROM leads`).bind(new Date(Date.now() - 7 * DIA * 1000).toISOString()),
    ]);
    return json({leads: l.results, n: n.results[0].n, resumo: t.results[0]});
  }
  if (p === '/painel/leads' && m === 'POST') {
    const d = await corpo(req), ls = Array.isArray(d.lista) ? d.lista.slice(0, 5000) : [d], qs = ls.map((x) => grava(env, x || {}, Array.isArray(d.lista) ? 'planilha' : 'painel')).filter(Boolean);
    if (!qs.length) return json({erro: 'Preencha nome e um e-mail válido.'}, 400);
    for (let i = 0; i < qs.length; i += 80) await env.DB.batch(qs.slice(i, i + 80));
    return json({ok: true, gravados: qs.length, pulados: ls.length - qs.length});
  }
  const id = +(/^\/painel\/leads\/(\d+)$/.exec(p)?.[1] ?? 0);
  if (id && m === 'PUT') {
    const d = await corpo(req), nome = corta(d.nome, 120), email = limpaEmail(d.email);
    if (!nome || !emailOk(email)) return json({erro: 'Preencha nome e um e-mail válido.'}, 400);
    const dono = await env.DB.prepare(`SELECT id FROM leads WHERE email = ? AND id <> ?`).bind(email, id).first();
    if (dono) return json({erro: 'Este e-mail já está em outro cadastro.'}, 409);
    await env.DB.prepare(`UPDATE leads SET nome = ?, email = ?, telefone = ?, cidade = ?, estado = ?, pico = ?, status = ? WHERE id = ?`).bind(nome, email, corta(d.telefone, 40), corta(d.cidade, 80), corta(d.estado, 40), corta(d.pico, 120), d.status === 'bloqueado' ? 'bloqueado' : 'ativo', id).run();
    return json({ok: true});
  }
  if (id && m === 'DELETE') { await env.DB.prepare(`DELETE FROM leads WHERE id = ?`).bind(id).run(); return json({ok: true}); }
  return json({erro: 'nao existe'}, 404);
};

export default {
  async fetch(req, env) {
    const url = new URL(req.url), p = url.pathname;
    try {
      if (p === '/' && req.method === 'GET') return new Response(PAGINA, {headers: {'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store', 'x-robots-tag': 'noindex', 'x-frame-options': 'DENY', 'referrer-policy': 'no-referrer', 'content-security-policy': "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"}});
      if (p === '/api/vert' && req.method === 'POST') {
        /* o Vert manda cada cadastro novo para ca, com o cabecalho Authorization: Bearer CHAVE_VERT */
        if (!env.CHAVE_VERT || env.CHAVE_VERT.length < 20 || !await igual(req.headers.get('authorization') || '', 'Bearer ' + env.CHAVE_VERT)) return json({erro: 'nao permitido'}, 401);
        await prepara(env); const q = grava(env, await corpo(req), 'vert'); if (!q) return json({erro: 'nome e email sao obrigatorios'}, 400); await q.run(); return json({ok: true});
      }
      if (p.startsWith('/api/')) return await doSite(req, env, url, await prepara(env));
      if (p.startsWith('/painel/')) return await doPainel(req, env, url, await prepara(env));
      return new Response('Nada por aqui.', {status: 404});
    } catch (e) { console.error(e); return json({erro: e instanceof SyntaxError || /grande|invalido/.test(e.message) ? 'Dados inválidos.' : 'Algo deu errado. Tente de novo.'}, e instanceof SyntaxError ? 400 : 500); }
  },
};

const PAGINA = /* html */ `<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex"><title>Painel do Check do Pico</title>
<style>
*{box-sizing:border-box}[hidden]{display:none!important}body{margin:0;background:#f3f8fa;color:#07293b;font:16px/1.45 Archivo,"Helvetica Neue",Arial,sans-serif}
button,input,select{font:inherit;color:inherit}button{cursor:pointer;min-height:44px;padding:0 18px;border:0;border-radius:22px;background:#e1eef4;font-weight:600}button:hover{background:#d0e4ed}
.p{background:#ff7a2f;color:#04293d;font-weight:700}.p:hover{background:#ff9150}.x{background:none;color:#a32d10}.x:hover{background:#fbe6df}
:focus-visible{outline:3px solid #ff7a2f;outline-offset:2px}
input,select{height:48px;border:1px solid #b9d0da;border-radius:12px;padding:0 14px;background:#fff;width:100%;min-width:0}
h1{font-size:20px;margin:0}h2{font-size:22px;margin:0 0 16px}label{display:grid;gap:5px;font-size:15px;font-weight:600}
.w{max-width:1160px;margin:auto;padding:0 16px}header{background:#06618f;color:#fff}header .w{display:flex;align-items:center;justify-content:space-between;min-height:64px}header button{background:#ffffff24}header button:hover{background:#ffffff3d}
#porta{max-width:380px;margin:12vh auto;padding:0 16px;display:grid;gap:16px}.erro{color:#a32d10;font-weight:600;margin:0}.erro:empty{display:none}
dl{display:flex;flex-wrap:wrap;gap:10px 40px;margin:26px 0}dl div{display:flex;flex-direction:column-reverse}dt{font-size:15px;color:#48697a}dd{margin:0;font-size:32px;font-weight:800;line-height:1.1;font-variant-numeric:tabular-nums}
.f{display:flex;flex-wrap:wrap;gap:10px;margin-bottom:16px}.f input{flex:1 1 260px}.f select{flex:0 1 170px}
table{width:100%;border-collapse:collapse;background:#fff;border-radius:14px;overflow:hidden}th{font-size:14px;color:#48697a;text-align:left;font-weight:600}th,td{padding:12px 14px;border-bottom:1px solid #dfebf0;vertical-align:top;overflow-wrap:anywhere}td small{display:block;color:#48697a;font-size:14px}td:last-child{text-align:right;white-space:nowrap}
.s{font-weight:700;white-space:nowrap}.s.b{color:#a32d10}.s.a{color:#0a6b45}.pg{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:16px 0 40px;color:#48697a}
dialog{border:0;border-radius:18px;padding:24px;width:min(560px,calc(100vw - 24px));color:inherit}dialog::backdrop{background:#04293d99}dialog form{display:grid;grid-template-columns:1fr 1fr;gap:14px}.l{grid-column:1/-1}.ac{display:flex;gap:10px;justify-content:flex-end;flex-wrap:wrap}.ac .x{margin-right:auto}
@media(max-width:760px){thead{display:none}tr{display:grid;grid-template-columns:1fr auto;border-bottom:1px solid #cfe0e7;padding:10px 0}td{border:0;padding:3px 14px}td:nth-child(1),td:nth-child(2),td:nth-child(3),td:last-child{grid-column:1/-1}td:last-child{text-align:left;padding-top:8px}td:empty{display:none}dialog form{grid-template-columns:1fr}}
</style></head><body>
<form id="porta" hidden><h1 style="font-size:26px">Painel do Check do Pico</h1><label>Senha<input type="password" id="senha" autocomplete="current-password" required></label><p class="erro" role="alert"></p><button class="p">Entrar</button></form>
<div id="app" hidden><header><div class="w"><h1>Check do Pico</h1><button id="sair">Sair</button></div></header><main class="w">
<dl id="resumo"></dl>
<div class="f"><input id="b" type="search" placeholder="Buscar nome, e-mail, telefone, cidade ou pico" aria-label="Buscar"><select id="s" aria-label="Situação"><option value="">Todos</option><option value="ativo">Com acesso</option><option value="bloqueado">Bloqueados</option></select><button class="p" id="novo">Cadastrar</button><button id="imp">Importar CSV</button><button id="exp">Baixar CSV</button><input type="file" id="arq" accept=".csv,text/csv" hidden></div>
<p id="aviso" role="status" style="font-weight:600;margin:0 0 12px"></p>
<table><thead><tr><th>Nome</th><th>Contato</th><th>Cidade e pico</th><th>Cadastro</th><th>Situação</th><th></th></tr></thead><tbody id="tb"></tbody></table>
<div class="pg"><button id="ant">Anteriores</button><span id="pag"></span><button id="prox">Próximos</button></div></main></div>
<dialog id="dlg"><h2></h2><form><label class="l">Nome<input name="nome" required maxlength="120"></label><label class="l">E-mail<input name="email" type="email" required maxlength="160"></label><label>Telefone ou WhatsApp<input name="telefone" maxlength="40"></label><label>Pico que mais surfa<input name="pico" maxlength="120"></label><label>Cidade<input name="cidade" maxlength="80"></label><label>Estado<input name="estado" maxlength="40"></label><label class="l">Situação<select name="status"><option value="ativo">Com acesso</option><option value="bloqueado">Bloqueado</option></select></label><p class="erro l" role="alert"></p><div class="ac l"><button type="button" class="x" id="apaga">Apagar</button><button type="button" id="fecha">Cancelar</button><button class="p">Salvar</button></div></form></dialog>
<script>
const $=(s)=>document.querySelector(s),CAMPOS=['nome','email','telefone','cidade','estado','pico'];let pg=0,n=0,atual=null,leads=[],confirma=0;
const api=async(m,p,d)=>{const r=await fetch('/painel/'+p,{method:m,headers:d?{'content-type':'application/json'}:m==='GET'?{}:{'content-type':'application/json'},body:m==='GET'?undefined:JSON.stringify(d||{})});const j=await r.json().catch(()=>({erro:'Sem resposta. Tente de novo.'}));if(r.status===401&&p!=='entrar')tela(false);if(!r.ok)throw new Error(j.erro||'Algo deu errado.');return j};
const tela=(v)=>{$('#app').hidden=!v;$('#porta').hidden=v;if(!v){dlg.open&&dlg.close();$('#senha').focus()}},dlg=$('#dlg'),f=$('#dlg form');
const el=(t,x,c)=>{const e=document.createElement(t);if(x!=null)e.textContent=x;if(c)e.className=c;return e},data=(i)=>i?new Date(i).toLocaleDateString('pt-BR'):'',diz=(t)=>{$('#aviso').textContent=t};
const carrega=async()=>{const j=await api('GET','leads?p='+pg+'&s='+$('#s').value+'&b='+encodeURIComponent($('#b').value));leads=j.leads;n=j.n;tela(true);
$('#resumo').replaceChildren(...[['Cadastros',j.resumo.total],['Com acesso',j.resumo.ativos],['Bloqueados',j.resumo.bloqueados],['Novos em 7 dias',j.resumo.semana]].map(([a,b])=>{const d=el('div');d.append(el('dt',a),el('dd',b.toLocaleString('pt-BR')));return d}));
$('#tb').replaceChildren(...leads.map((l)=>{const tr=el('tr'),td=(a,b)=>{const t=el('td',a);if(b)t.append(el('small',b));return t},a=el('td'),e=el('button','Editar');e.setAttribute('aria-label','Editar '+l.nome);e.onclick=()=>abre(l);a.append(e);const s=el('td');s.append(el('span',l.status==='ativo'?'Com acesso':'Bloqueado','s '+l.status[0]));tr.append(td(l.nome),td(l.email,l.telefone),td([l.cidade,l.estado].filter(Boolean).join(', '),l.pico),td(data(l.criado),l.ultimo?'Último acesso em '+data(l.ultimo):''),s,a);return tr}));
if(!leads.length){const tr=el('tr'),t=el('td',$('#b').value||$('#s').value?'Ninguém encontrado com esse filtro.':'Nenhum cadastro ainda. Cadastre uma pessoa ou importe um CSV.');t.colSpan=6;t.style.cssText='text-align:left;white-space:normal';tr.append(t);$('#tb').append(tr)}
$('#pag').textContent=n?(pg*50+1)+' a '+Math.min(n,pg*50+50)+' de '+n:'';$('#ant').disabled=!pg;$('#prox').disabled=(pg+1)*50>=n};
const abre=(l)=>{atual=l;confirma=0;f.reset();f.querySelector('.erro').textContent='';$('#dlg h2').textContent=l?'Editar cadastro':'Novo cadastro';$('#apaga').hidden=!l;$('#apaga').textContent='Apagar';f.status.closest('label').hidden=!l;if(l)[...CAMPOS,'status'].forEach((k)=>{f.elements[k].value=l[k]});dlg.showModal()};
f.onsubmit=async(e)=>{e.preventDefault();const d=Object.fromEntries(new FormData(f));try{atual?await api('PUT','leads/'+atual.id,d):await api('POST','leads',d);dlg.close();diz('Cadastro de '+d.nome+' salvo.');await carrega()}catch(x){f.querySelector('.erro').textContent=x.message}};
$('#apaga').onclick=async()=>{if(!confirma++){$('#apaga').textContent='Apagar de vez?';return}try{await api('DELETE','leads/'+atual.id);dlg.close();diz('Cadastro apagado.');await carrega()}catch(x){f.querySelector('.erro').textContent=x.message}};
$('#fecha').onclick=()=>dlg.close();$('#novo').onclick=()=>abre(null);$('#ant').onclick=()=>{pg--;carrega()};$('#prox').onclick=()=>{pg++;carrega()};
let t;$('#b').oninput=()=>{clearTimeout(t);t=setTimeout(()=>{pg=0;carrega()},300)};$('#s').onchange=()=>{pg=0;carrega()};
$('#sair').onclick=async()=>{await api('POST','sair');tela(false)};
$('#porta').onsubmit=async(e)=>{e.preventDefault();const r=$('#porta .erro');r.textContent='';try{await api('POST','entrar',{senha:$('#senha').value});$('#senha').value='';await carrega()}catch(x){r.textContent=x.message}};
$('#exp').onclick=async()=>{const j=await api('GET','leads?tudo=1&s='+$('#s').value+'&b='+encodeURIComponent($('#b').value)),c=(v)=>{v=String(v??'');if(/^[=+@\\t-]/.test(v))v="'"+v;return '"'+v.replace(/"/g,'""')+'"'},k=[...CAMPOS,'status','origem','criado','ultimo'];const a=el('a');a.href=URL.createObjectURL(new Blob(['\\ufeff'+[k.join(';'),...j.leads.map((l)=>k.map((x)=>c(l[x])).join(';'))].join('\\r\\n')],{type:'text/csv'}));a.download='cadastros-check-do-pico.csv';a.click()};
$('#imp').onclick=()=>$('#arq').click();
const lerCsv=(s)=>{s=s.replace(/^\\ufeff/,'');const c=s.split('\\n')[0],sep=(c.match(/;/g)||[]).length>=(c.match(/,/g)||[]).length?';':',',L=[[]];let v='',q=false;for(let i=0;i<s.length;i++){const x=s[i];if(q){if(x==='"'){if(s[i+1]==='"'){v+='"';i++}else q=false}else v+=x}else if(x==='"')q=true;else if(x===sep){L.at(-1).push(v);v=''}else if(x==='\\n'){L.at(-1).push(v.replace(/\\r$/,''));v='';L.push([])}else v+=x}L.at(-1).push(v);return L.filter((l)=>l.some((x)=>x.trim()))};
const NOMES={nome:/^(nome|name|contato)/,email:/^e-?mail/,telefone:/^(telefone|whatsapp|celular|phone|fone)/,cidade:/^(cidade|city)/,estado:/^(estado|uf|state)/,pico:/^pico/};
$('#arq').onchange=async(e)=>{const a=e.target.files[0];e.target.value='';if(!a)return;try{const [h,...ls]=lerCsv(await a.text()),cab=h.map((x)=>x.trim().toLowerCase()),pos=Object.fromEntries(CAMPOS.map((k)=>[k,cab.findIndex((x)=>NOMES[k].test(x))]));if(pos.nome<0||pos.email<0)throw new Error('O CSV precisa ter as colunas nome e email na primeira linha.');let g=0,p=0;const it=ls.map((l)=>Object.fromEntries(CAMPOS.map((k)=>[k,pos[k]<0?'':l[pos[k]]??''])));if(!it.length)throw new Error('O CSV não tem nenhuma pessoa.');for(let i=0;i<it.length;i+=1000){const j=await api('POST','leads',{lista:it.slice(i,i+1000)});g+=j.gravados;p+=j.pulados}pg=0;await carrega();diz(g+(g===1?' cadastro importado.':' cadastros importados.')+(p?' '+p+(p===1?' pulado':' pulados')+' por falta de nome ou e-mail válido.':''))}catch(x){diz(x.message)}};
carrega().catch((x)=>{$('#porta').hidden&&$('#app').hidden&&tela(false)});
</script></body></html>`;
