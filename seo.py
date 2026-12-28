#!/usr/bin/env python3
"""Check do Pico: gera as paginas de busca, o sitemap e os arquivos de GEO.

Roda depois do atualizar.py, dentro da rotina do GitHub. Le site/praias.json e
site/dados/previsao.json e escreve dentro de site/:

  previsao-de-ondas/<estado>/                        17 paginas de estado
  previsao-de-ondas/<estado>/<cidade>/              185 paginas de cidade
  previsao-de-ondas/<estado>/<cidade>/<pico>/       512 paginas de pico
  previsao-de-ondas/<...>/<pico>/index.md           a mesma pagina em Markdown, para as IAs
  previsao.css                                      o estilo das paginas de busca
  sitemap.xml e sitemap-*.xml                       o mapa do site
  robots.txt                                        quem pode entrar
  llms.txt                                          o resumo do site para ChatGPT, Perplexity e afins

As paginas de busca sao estaticas e leves: trazem a resposta pronta (vai dar onda
ou nao, altura, vento, melhores dias e os picos vizinhos) e levam para o app.
Mostram os mesmos DIAS_LIVRES dias que o site mostra para quem nao se cadastrou.

As contas aqui sao as mesmas do site/index.html (lerei, energia, entra, nota).
Se a regra mudar la, muda aqui tambem, senao a pagina e o app divergem.
"""
import datetime as dt
import json
import math
import os
import re
import shutil
import sys
import unicodedata

AQUI = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.join(AQUI, "site")
PRAIAS = os.path.join(SITE, "praias.json")
PREVISAO = os.path.join(SITE, "dados", "previsao.json")
PASTA = "previsao-de-ondas"  # a pasta que vira o comeco de toda URL de busca

BASE = os.environ.get("CDP_URL", "https://checkdopico.com.br").rstrip("/")
DIAS_LIVRES = int(os.environ.get("CDP_DIAS_LIVRES", "5"))  # igual ao DIAS_LIVRES do site
VIZINHOS = 8  # quantos picos vizinhos cada pagina linka
# Fase 1 (padrao): so as praias com posicao conferida entram no Google. As aproximadas
# ganham pagina (o link interno funciona) com noindex e ficam fora do sitemap, para nao
# soltar 300 paginas parecidas de uma vez. CDP_SEO_TUDO=1 libera todas.
TUDO = os.environ.get("CDP_SEO_TUDO", "0") == "1"
FUSO = dt.timezone(dt.timedelta(hours=-3))

EST = {
    "AP": "Amapá", "PA": "Pará", "MA": "Maranhão", "PI": "Piauí", "CE": "Ceará",
    "RN": "Rio Grande do Norte", "PB": "Paraíba", "PE": "Pernambuco", "AL": "Alagoas",
    "SE": "Sergipe", "BA": "Bahia", "ES": "Espírito Santo", "RJ": "Rio de Janeiro",
    "SP": "São Paulo", "PR": "Paraná", "SC": "Santa Catarina", "RS": "Rio Grande do Sul",
}
# "no Espirito Santo", "na Bahia", "em Alagoas": a preposicao certa em cada titulo
PREP = {
    "AP": "no", "PA": "no", "MA": "no", "PI": "no", "CE": "no", "RN": "no",
    "PB": "na", "PE": "em", "AL": "em", "SE": "em", "BA": "na", "ES": "no",
    "RJ": "no", "SP": "em", "PR": "no", "SC": "em", "RS": "no",
}
ROSA = ["N", "NNE", "NE", "ENE", "L", "ESE", "SE", "SSE", "S", "SSO", "SO", "OSO", "O", "ONO", "NO", "NNO"]
POR = ["norte", "norte nordeste", "nordeste", "leste nordeste", "leste", "leste sudeste",
       "sudeste", "sul sudeste", "sul", "sul sudoeste", "sudoeste", "oeste sudoeste",
       "oeste", "oeste noroeste", "noroeste", "norte noroeste"]
SEM = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]
SEMANA = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]
MES = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
VER = ["Condição ruim", "Condição regular", "Condição boa", "Condição muito boa"]
NIVEL = ["Ruim", "Regular", "Boa", "Muito boa"]  # a mesma escala, para a coluna Condição das tabelas
ORI = {"swell": "Swell", "vento": "Onda de vento", "misto": "Misto"}
FAIXA_P = ["muito baixa", "baixa", "moderada", "alta", "muito alta"]
LIM_P = [5, 15, 30, 45]  # kW por metro de onda


def acha_gtm():
    """Pega o conteiner do Gerenciador de tags do proprio site/index.html.
    Assim as paginas de busca medem no mesmo lugar que o app, sem repetir o numero aqui."""
    try:
        with open(os.path.join(SITE, "index.html"), encoding="utf-8") as fp:
            m = re.search(r"GTM-[A-Z0-9]{4,10}", fp.read())
        return m.group(0) if m else None
    except OSError:
        return None


GTM = os.environ.get("CDP_GTM") or None  # preenchido no main, do index.html


def log(*a):
    print(*a, flush=True)


def jround(x):
    """Arredonda como o Math.round do navegador: meio sempre para cima."""
    return math.floor(x + 0.5)


def slug(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", s.lower())).strip("-")


def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def br(n, casas=1):
    """1234.5 vira 1.234,5: numero como se escreve no Brasil."""
    s = f"{n:,.{casas}f}"
    return s.replace(",", "\u0000").replace(".", ",").replace("\u0000", ".")


def kmh(nos):
    return jround(nos * 1.852)


def ri(g):
    return jround(g / 22.5) % 16


# ---------- as regras do site, iguaizinhas ----------

def entra(ab, direcao):
    """A ondulacao entra na praia? 2 direto, 1 de lado, 0 quase nao entra."""
    def v(k):
        return int(ab[(k + 18) % 18])
    k = jround(direcao / 20) % 18
    if v(k) == 2:
        return 2
    return 1 if (v(k - 1) == 2 or v(k + 1) == 2) else 0


def energia(H):
    """Joules por metro quadrado de mar: rho*g*Hs^2/16."""
    return jround(628 * H * H / 10) * 10


def potencia(H, T):
    """kW por metro de onda: rho*g^2*Hs^2*T/(64*pi)."""
    return .49 * H * H * T


def kw(w):
    return f"{br(w, 1 if .05 <= w < 9.95 else 0)} kW"


def faixa_p(w):
    return len([t for t in LIM_P if w >= t])


def corpo(m):
    for lim, txt in ((.35, "na altura do tornozelo"), (.7, "na altura do joelho"),
                     (1.15, "na altura da cintura"), (1.45, "na altura do peito"),
                     (1.75, "na altura da cabeça")):
        if m < lim:
            return txt
    return "acima da cabeça"


def forca(k):
    return "fraco" if k <= 9 else "leve" if k <= 19 else "moderado" if k <= 30 else "forte"


def efeito(tipo, k):
    """O que o vento faz com a onda: a mesma regra do efeito() no site/index.html."""
    if k <= 9:
        return "quase não interfere na formação"
    if tipo == "terral":
        return ("favorece a formação e deixa a parede lisa" if k <= 28
                else "segura a onda e dificulta a entrada")
    if tipo == "lateral":
        return "altera pouco a superfície" if k <= 19 else "deixa a superfície irregular"
    return "deixa a superfície irregular" if k <= 19 else "desorganiza a onda e prejudica a formação"


def lerei(p, v):
    """Transforma uma linha crua da previsao na leitura que a pagina mostra."""
    dia, hora, H, direcao, T, sH, sDir, sT, vH, vDir, vT, nos, raj, wdir, hpa, eH, eT = v
    parte = ((vH or 0) / H) ** 2 if H else 0
    f = p.get("fator") or 1
    if f != 1:
        H, sH, vH, eH = (None if x is None else jround(x * f * 10) / 10 for x in (H, sH, vH, eH))
    dif = abs(((wdir - p["frente"] + 180) % 360 + 360) % 360 - 180)
    tipo = "terral" if dif >= 120 else "lateral" if dif > 60 else "maral"
    if nos <= 5:
        pv = 2
    elif tipo == "terral":
        pv = 2 if nos <= 15 else .5
    elif tipo == "lateral":
        pv = .5 if nos <= 10 else -.5
    else:
        pv = -.5 if nos <= 10 else -2
    en = entra(p["ab"], direcao)
    nota = jround(10 * max(0, min(10, min(6, 1.5 * math.sqrt(H * H * T))
                                  + max(0, min(2, (T - 6) / 3)) + pv - [3, 1, 0][en]))) / 10
    j, pot = energia(H), potencia(H, T)
    origem = "vento" if (T <= 7 or (T == 8 and parte >= .5)) else "misto" if parte >= .5 else "swell"
    return {
        "dia": dia, "hora": hora, "H": H, "dir": direcao, "T": T,
        "sH": sH, "sDir": sDir, "sT": sT, "vH": vH, "vDir": vDir, "vT": vT,
        "v": kmh(nos), "raj": None if raj is None else kmh(raj), "wdir": wdir,
        "hpa": hpa, "eH": eH, "eT": eT, "en": en, "tipo": tipo, "nota": nota,
        "origem": origem, "j": j, "pot": pot, "fp": faixa_p(pot),
        "nv": 3 if nota >= 7 else 2 if nota >= 5.5 else 1 if nota >= 4 else 0,
    }


def grau(c):
    """26.0 vira "26", 20.6 vira "20,6": o mesmo que o site mostra."""
    return br(c, 0) if float(c).is_integer() else br(c, 1)


def roupa(c):
    """O que vestir, pelos mesmos limites do site."""
    if c is None:
        return None
    return ("Lycra é suficiente." if c >= 25 else "Short john recomendado." if c >= 21
            else "Long john recomendado." if c >= 17 else "Long john espesso e bota.")


def encurta(txt, limite):
    """Corta no ponto final ou no espaco mais proximo, sem deixar frase pela metade."""
    if len(txt) <= limite:
        return txt
    corte = txt[:limite]
    ponto = max(corte.rfind(". "), corte.rfind("! "))
    return (corte[:ponto + 1] if ponto > limite * 0.6 else corte[:corte.rfind(" ")]).rstrip(" ,.;") + "."


def frase(r):
    """A leitura em uma frase, no mesmo tom do site."""
    return (f"onda de {br(r['H'])} m ({corpo(r['H'])}), {ORI[r['origem']].lower()} "
            f"de {r['T']} s, vento {forca(r['v'])} {r['tipo']} de {r['v']} km/h")


def janelas(ab):
    """Os rumos de onde a ondulacao entra direto na praia, lidos da abertura da costa.
    A abertura tem 18 numeros, um a cada 20 graus a partir do norte: 2 e mar aberto."""
    abertos = [k for k in range(18) if int(ab[k]) == 2]
    if not abertos or len(abertos) == 18:
        return []
    faixas, atual = [], [abertos[0]]
    for k in abertos[1:]:
        if k == atual[-1] + 1:
            atual.append(k)
        else:
            faixas.append(atual)
            atual = [k]
    faixas.append(atual)
    # a costa da volta: se o fim encosta no comeco, e uma faixa so
    if len(faixas) > 1 and faixas[0][0] == 0 and faixas[-1][-1] == 17:
        faixas[0] = faixas[-1] + faixas[0]
        faixas.pop()
    saida = []
    for f in faixas:
        a1, a2 = POR[ri(f[0] * 20)], POR[ri(f[-1] * 20)]
        saida.append(a1 if a1 == a2 else f"de {a1} a {a2}")
    return saida


def haversine(a, b):
    R = 6371.0
    la1, lo1, la2, lo2 = map(math.radians, (a["lat"], a["lon"], b["lat"], b["lon"]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * R * math.asin(math.sqrt(h))


# ---------- carga ----------

def carrega():
    with open(PRAIAS, encoding="utf-8") as fp:
        cru = json.load(fp)
    if not os.path.exists(PREVISAO):
        sys.exit("ERRO: site/dados/previsao.json nao existe. Rode o atualizar.py antes.")
    with open(PREVISAO, encoding="utf-8") as fp:
        prev = json.load(fp)

    picos = []
    for q in cru:
        uf = q["uf"]
        if uf not in EST:
            continue
        ponto = prev["praias"].get(q["id"])
        picos.append({
            "id": q["id"],
            "nome": q["nome"],
            "cidade": q["cidade"],
            "uf": uf,
            "estado": EST[uf],
            "lat": q["lat"],
            "lon": q["lon"],
            "frente": q.get("olha") if q.get("olha") is not None else 90,
            "ab": q.get("abertura") or "2" * 18,
            "fator": q.get("fator") or 1,  # praia abrigada: parte da onda de mar aberto que chega nela
            "apelidos": [x.strip() for x in (q.get("apelidos") or "").split(",") if x.strip()],
            "aproximada": bool(q.get("aproximada")),
            "pt": ponto[0] if ponto else None,
            "km": ponto[1] if ponto else None,
            "e_slug": slug(EST[uf]),
            "c_slug": slug(q["cidade"]),
            "p_slug": q["id"][len(uf) + 1:],
        })
    for p in picos:
        p["caminho"] = f"/{PASTA}/{p['e_slug']}/{p['c_slug']}/{p['p_slug']}/"
    return picos, prev


def leituras_do_pico(p, prev):
    """Todas as leituras completas (9h e 15h) daquele pico, por dia."""
    if p["pt"] is None:
        return {}
    por_dia = {}
    for v in prev["leituras"][p["pt"]]:
        r = lerei(p, v)
        por_dia.setdefault(r["dia"], []).append(r)
    for rs in por_dia.values():
        rs.sort(key=lambda r: r["hora"])
    return por_dia


# ---------- pedacos de HTML ----------

CSS = """/* Paginas de busca do Check do Pico: leves, sem script, mesma cara do site. */
:root{color-scheme:light dark;--mar:#06618f;--sol:#ff7a2f;
--bg:light-dark(#fff,#042c42);--ink:light-dark(#07293b,#eef8fb);--fraco:light-dark(#48697a,#a3c4d2);
--linha:light-dark(#d3e3ea,#17506c);--suave:light-dark(#e7f4f9,#083a55);--azul:light-dark(#0b7fb0,#3fb6dd);
--laranja:light-dark(#f26a1b,#ff8c47)}
*{box-sizing:border-box;min-width:0}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 Archivo,"Helvetica Neue",Arial,sans-serif}
h1,h2,h3{font-stretch:118%;font-weight:800;line-height:1.08;letter-spacing:-.02em;margin:0;text-wrap:balance}
h1{font-size:clamp(28px,6vw,42px)}h2{font-size:clamp(21px,3.4vw,28px);margin-top:36px}
h3{font-size:18px;margin-top:22px}p{margin:.6em 0}a{color:inherit}
.w{width:100%;max-width:820px;margin:0 auto;padding:0 16px}
header{background:var(--mar);color:#fff}
header .w{display:flex;align-items:center;gap:10px;min-height:56px;font-weight:800;font-stretch:118%}
header a{text-decoration:none}
nav.trilha{font-size:13px;color:var(--fraco);padding:14px 0 0}
nav.trilha a{color:var(--fraco)}
.resposta{font-size:19px;line-height:1.5;background:var(--suave);border-left:4px solid var(--sol);
border-radius:0 10px 10px 0;padding:14px 16px;margin:16px 0}
.resposta b{font-stretch:112%}
.agora{display:flex;flex-wrap:wrap;gap:8px;margin:14px 0}
.agora span{background:var(--suave);border-radius:999px;padding:5px 12px;font-size:14px;font-weight:600}
.cta{display:inline-block;background:var(--sol);color:#04293d;font-weight:800;text-decoration:none;
border-radius:26px;padding:13px 22px;margin:8px 0 4px}
table{border-collapse:collapse;width:100%;font-size:14px;margin:10px 0}
th,td{text-align:left;padding:9px 8px;border-bottom:1px solid var(--linha);vertical-align:top}
th{font-weight:700;color:var(--fraco);font-size:12px;text-transform:uppercase;letter-spacing:.04em}
td.n{font-variant-numeric:tabular-nums;white-space:nowrap}
ul.picos{list-style:none;padding:0;margin:10px 0;display:grid;gap:2px;
grid-template-columns:repeat(auto-fill,minmax(220px,1fr))}
ul.picos a{display:block;padding:10px 12px;border-radius:9px;text-decoration:none;background:var(--suave)}
ul.picos small{display:block;color:var(--fraco);font-weight:500}
.v0{color:var(--fraco)}.v1{color:var(--fraco)}.v2{color:var(--azul);font-weight:700}
.v3{color:var(--laranja);font-weight:700}
footer{margin:48px 0 0;padding:22px 0 40px;border-top:1px solid var(--linha);font-size:13px;color:var(--fraco)}
footer a{color:var(--fraco)}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
@media(max-width:480px){th,td{padding:8px 5px}}
"""


def gtm_cabeca():
    if not GTM:
        return ""
    return ("\n<script>(function(w,d,s,l,i){w[l]=w[l]||[];w[l].push({'gtm.start':new Date().getTime(),"
            "event:'gtm.js'});var f=d.getElementsByTagName(s)[0],j=d.createElement(s),"
            "dl=l!='dataLayer'?'&l='+l:'';j.async=true;j.src='https://www.googletagmanager.com/gtm.js?id='"
            "+i+dl;f.parentNode.insertBefore(j,f);})(window,document,'script','dataLayer','" + GTM + "');</script>")


def gtm_corpo():
    if not GTM:
        return ""
    return (f'<noscript><iframe src="https://www.googletagmanager.com/ns.html?id={GTM}" height="0" '
            f'width="0" style="display:none;visibility:hidden"></iframe></noscript>\n')


def cabeca(titulo, descricao, caminho, jsonld, md=False, indexa=True):
    url = BASE + caminho
    robots_tag = ("index,follow,max-image-preview:large,max-snippet:-1" if indexa
                  else "noindex,follow")
    alt = f'\n<link rel="alternate" type="text/markdown" href="{url}index.md">' if md else ""
    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(titulo)}</title>
<meta name="description" content="{esc(descricao)}">
<link rel="canonical" href="{url}">{alt}
<meta property="og:type" content="website">
<meta property="og:locale" content="pt_BR">
<meta property="og:site_name" content="Check do Pico">
<meta property="og:title" content="{esc(titulo)}">
<meta property="og:description" content="{esc(descricao)}">
<meta property="og:url" content="{url}">
<meta property="og:image" content="{BASE}/capa.jpg">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta name="twitter:card" content="summary_large_image">
<meta name="robots" content="{robots_tag}">
<meta name="theme-color" content="#06618f">
<link rel="icon" href="{BASE}/icone.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="{BASE}/icone-180.png">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Archivo:wdth,wght@62..125,100..900&amp;display=swap">
<link rel="stylesheet" href="{BASE}/previsao.css">{gtm_cabeca()}
<script type="application/ld+json">{json.dumps(jsonld, ensure_ascii=False, separators=(",", ":"))}</script>
</head>
<body>
{gtm_corpo()}<header><div class="w"><a href="{BASE}/">Check do Pico</a></div></header>
<main class="w">
"""


def trilha(itens):
    """Caminho de migalhas visivel. itens: [(texto, caminho ou None)]"""
    partes = []
    for texto, cam in itens:
        partes.append(f'<a href="{BASE}{cam}">{esc(texto)}</a>' if cam else esc(texto))
    return '<nav class="trilha">' + " › ".join(partes) + "</nav>\n"


def trilha_ld(itens):
    return {
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": i + 1, "name": t,
             **({"item": BASE + c} if c else {})}
            for i, (t, c) in enumerate(itens)
        ],
    }


def rodape(extra=""):
    return f"""</main>
<footer><div class="w">
<p>{extra}Previsão dos modelos GFS e GFS-Wave da NOAA (domínio público) e do ECMWF Open Data (CC BY 4.0).
Posição das praias do OpenStreetMap (ODbL). O Check do Pico mostra leituras tratadas, não o dado original,
e não é um produto da NOAA nem do ECMWF.</p>
<p>Antes de entrar, olhe o mar de verdade e confira os avisos da
<a href="https://www.marinha.mil.br/" rel="nofollow">Marinha do Brasil</a>.
Não use esta página para segurança no mar.</p>
<p><a href="{BASE}/">Check do Pico</a> ·
<a href="{BASE}/{PASTA}/">Todos os picos</a> ·
<a href="{BASE}/politica-de-privacidade">Política de Privacidade</a> ·
feito pela <a href="https://convertido.com.br">Convertido</a>, em Vila Velha (ES)</p>
</div></footer>
</body>
</html>
"""


def tabela_dias(p, por_dia, dias, limite):
    """A faixa de dias em tabela de verdade, que o Google le sem rodar script."""
    linhas = []
    for i, iso in enumerate(dias[:limite]):
        rs = por_dia.get(i)
        if not rs:
            continue
        melhor = max(rs, key=lambda r: r["nota"])
        maior = max(rs, key=lambda r: r["H"])
        d = dt.date.fromisoformat(iso)
        quando = f"{SEM[d.weekday()]}, {d.day}/{d.month}"
        linhas.append(
            f'<tr><th scope="row">{quando}</th>'
            f'<td class="n">{br(maior["H"])} m</td>'
            f'<td class="n">{maior["T"]} s</td>'
            f'<td class="n">{melhor["v"]} km/h {melhor["tipo"]}</td>'
            f'<td class="v{melhor["nv"]}">{NIVEL[melhor["nv"]]}</td></tr>'
        )
    if not linhas:
        return ""
    return ('<table><caption class="sr">Previsão dia a dia</caption><thead><tr>'
            '<th scope="col">Dia</th><th scope="col">Onda</th><th scope="col">Período</th>'
            '<th scope="col">Vento</th><th scope="col">Condição</th></tr></thead><tbody>'
            + "".join(linhas) + "</tbody></table>")


def lista_picos(picos, atual=None, mostra_cidade=True, dados=None):
    itens = []
    for q in picos:
        if atual and q["id"] == atual:
            continue
        linha2 = f"{q['cidade']}, {q['uf']}" if mostra_cidade else ""
        if dados and q["id"] in dados:
            r = dados[q["id"]]
            linha2 = (linha2 + " · " if linha2 else "") + f"{br(r['H'])} m, {r['T']} s"
        itens.append(f'<li><a href="{BASE}{q["caminho"]}">{esc(q["nome"])}'
                     f'{f"<small>{esc(linha2)}</small>" if linha2 else ""}</a></li>')
    return '<ul class="picos">' + "".join(itens) + "</ul>" if itens else ""


# ---------- as paginas ----------

def pagina_pico(p, prev, dias, vizinhos, agora, ranking=None):
    por_dia = leituras_do_pico(p, prev)
    hoje = por_dia.get(0) or []
    agua = prev["pontos"][p["pt"]][2] if p["pt"] is not None else None
    nome, cidade, uf, estado = p["nome"], p["cidade"], p["uf"], p["estado"]
    itens = [
        ("Início", "/"),
        (estado, f"/{PASTA}/{p['e_slug']}/"),
        (cidade, f"/{PASTA}/{p['e_slug']}/{p['c_slug']}/"),
        (nome, None),
    ]

    # a resposta pronta, em uma frase: e o que o Google e as IAs citam
    if hoje:
        r = max(hoje, key=lambda x: x["nota"])
        titulo = f"Previsão de ondas em {nome}, {cidade} ({uf})"
        if len(titulo) > 62:
            titulo = f"Previsão de ondas em {nome} ({uf})"
        desc = encurta(f"{nome} hoje: {br(r['H'])} m, {r['T']} s, vento de {r['v']} km/h {r['tipo']}. "
                       f"{VER[r['nv']]}. Previsão dia a dia, swell e melhores dias, "
                       f"4 atualizações por dia.", 165)
        resposta = (f"<p class=\"resposta\"><b>Hoje em {esc(nome)}, às {r['hora']}h:</b> {frase(r)}. "
                    f"A ondulação vem de {POR[ri(r['dir'])]} e "
                    f"{'entra direto na praia' if r['en'] == 2 else 'entra de lado, por isso deve chegar menor' if r['en'] == 1 else 'quase não entra, porque a costa protege a praia dessa direção'}. "
                    f"Avaliação do dia: <b class=\"v{r['nv']}\">{VER[r['nv']].lower()}</b>.</p>")
        fichas = [f"{br(r['H'])} m", f"{r['T']} s", f"{ROSA[ri(r['dir'])]}",
                  f"vento {r['v']} km/h {r['tipo']}", f"{br(r['j'], 0)} J, {kw(r['pot'])}, potência {FAIXA_P[r['fp']]}"]
        if agua:
            fichas.append(f"água {grau(agua)} °C")
        agora_html = '<div class="agora">' + "".join(f"<span>{esc(x)}</span>" for x in fichas) + "</div>"
    else:
        r = None
        titulo = f"Previsão de ondas em {nome}, {cidade} ({uf})"
        if len(titulo) > 62:
            titulo = f"Previsão de ondas em {nome} ({uf})"
        desc = encurta(f"Previsão de ondas em {nome}, {cidade} ({uf}): altura, período, swell, "
                       f"vento e os melhores dias para surfar, com 4 atualizações por dia.", 165)
        resposta = ""
        agora_html = ""

    # melhores dias: so os dias liberados, do melhor para o pior, no maximo 3
    bons = []
    for i in range(min(DIAS_LIVRES, len(dias))):
        for x in por_dia.get(i, []):
            bons.append((i, x))
    bons = [b for b in sorted(bons, key=lambda b: -b[1]["nota"]) if b[1]["nv"] >= 2][:3]
    melhores = ""
    if bons:
        linhas = []
        for i, x in bons:
            d = dt.date.fromisoformat(dias[i])
            linhas.append(f"<li><b>{SEMANA[d.weekday()].capitalize()}, {d.day}/{d.month}, {x['hora']}h</b>: "
                          f"{frase(x)}. <span class=\"v{x['nv']}\">{VER[x['nv']]}</span></li>")
        melhores = (f"<h2>Melhores condições em {esc(nome)}</h2><ul>" + "".join(linhas) + "</ul>")

    tabela = tabela_dias(p, por_dia, dias, DIAS_LIVRES)
    presos = max(0, len(dias) - DIAS_LIVRES)
    aviso = (f"<p>Esta página mostra {DIAS_LIVRES} dias. Os outros {presos} dias, o gráfico de hora em hora "
             f"e a leitura completa de {esc(nome)} são gratuitos, mediante cadastro.</p>" if presos else "")

    vz = lista_picos(vizinhos, atual=p["id"])
    aprox = ("<p>A posição desta praia é aproximada. Se você conhece o pico e encontrou alguma diferença, "
             "fale conosco pelo Instagram.</p>" if p["aproximada"] else "")
    dist = (f"<p>O modelo calcula o mar em um ponto a {p['km']} km desta praia. Fundo, pedras, ilhas e boca de rio "
            f"alteram a onda que chega ao pico.</p>" if p.get("km") else "")

    ld = {"@context": "https://schema.org", "@graph": [
        {"@type": "WebPage", "@id": BASE + p["caminho"] + "#pagina",
         "url": BASE + p["caminho"], "name": titulo, "description": desc,
         "inLanguage": "pt-BR", "dateModified": agora.isoformat(),
         "isPartOf": {"@id": BASE + "/#site"},
         "about": {"@id": BASE + p["caminho"] + "#praia"},
         "breadcrumb": {"@id": BASE + p["caminho"] + "#trilha"}},
        {"@type": "Beach", "@id": BASE + p["caminho"] + "#praia", "name": nome,
         **({"alternateName": p["apelidos"]} if p["apelidos"] else {}),
         "url": BASE + p["caminho"],
         "geo": {"@type": "GeoCoordinates", "latitude": p["lat"], "longitude": p["lon"]},
         "address": {"@type": "PostalAddress", "addressLocality": cidade,
                     "addressRegion": uf, "addressCountry": "BR"},
         "containedInPlace": {"@type": "City", "name": cidade,
                              "containedInPlace": {"@type": "State", "name": estado}}},
        {**trilha_ld(itens), "@id": BASE + p["caminho"] + "#trilha"},
    ]}

    html = cabeca(titulo, desc, p["caminho"], ld, md=True, indexa=TUDO or not p["aproximada"])
    html += trilha(itens)
    html += f"<h1>Previsão de ondas em {esc(nome)}</h1>"
    sub = f"{cidade}, {estado}."
    if p["apelidos"]:
        sub += " Também chamada de " + ", ".join(p["apelidos"]) + "."
    html += f"<p>{esc(sub)}</p>"
    html += resposta + agora_html
    html += f'<p><a class="cta" href="{BASE}/#{p["id"]}">Ver a previsão completa de {esc(nome)}</a></p>'
    if tabela:
        html += f"<h2>Vai dar onda em {esc(nome)} nos próximos dias?</h2>" + tabela + aviso
    html += melhores
    # agua, roupa e a posicao do pico na cidade: o fecho do bloco de hoje
    hoje_extra = ""
    if agua is not None:
        hoje_extra += f"<p>A água está a {grau(agua)} °C em frente a {esc(nome)}. {roupa(agua)}</p>"
    if ranking and ranking[1] > 1:
        pos, total = ranking
        if pos == 1:
            hoje_extra += (f"<p>Entre os {total} picos de {esc(cidade)}, {esc(nome)} tem a melhor "
                           f"condição prevista para hoje.</p>")
        else:
            hoje_extra += (f"<p>Entre os {total} picos de {esc(cidade)}, {esc(nome)} está em {pos}º na "
                           f"avaliação de hoje. Compare com os picos vizinhos antes de sair.</p>")
    html += hoje_extra

    # de onde a ondulacao precisa vir: isso muda de praia para praia e e o que nenhum concorrente conta
    jan = janelas(p["ab"])
    if jan:
        html += f"<h2>De onde a ondulação precisa vir em {esc(nome)}</h2>"
        html += (f"<p>A praia olha para {POR[ri(p['frente'])]} e recebe mar aberto "
                 f"{', '.join(jan)}. Ondulação que vem de fora desses rumos chega de lado ou "
                 f"encontra terra antes e perde força no caminho.</p>")
        if r:
            onde = "entra direto" if r["en"] == 2 else "entra de lado" if r["en"] == 1 else "quase não entra"
            html += (f"<p>A ondulação de hoje vem de {POR[ri(r['dir'])]} e {onde}"
                     f"{', o que reduz a avaliação do dia' if r['en'] == 0 else ''}.</p>")

    # o texto de apoio fala do que esta nesta pagina hoje, nao e o mesmo paragrafo em toda praia
    html += "<h2>Como ler esta previsão</h2>"
    if r:
        if r["origem"] == "swell":
            html += (f"<p>A onda de hoje é <b>swell</b>: ondulação formada longe da costa, que chega "
                     f"mais organizada, com {r['T']} s entre uma onda e outra. Quanto maior o período, maior a "
                     f"potência na arrebentação. A potência de hoje é {FAIXA_P[r['fp']]}: {kw(r['pot'])} por metro "
                     f"de onda, com {br(r['j'], 0)} J de energia.</p>")
        elif r["origem"] == "vento":
            html += (f"<p>A onda de hoje é <b>onda de vento</b>: mar gerado pelo vento local, com período "
                     f"curto, de {r['T']} s, e menos potência que um swell da mesma altura. Nesse cenário, a "
                     f"qualidade depende principalmente do vento de cada horário. A potência de hoje é "
                     f"{FAIXA_P[r['fp']]}: {kw(r['pot'])} por metro de onda, com {br(r['j'], 0)} J de energia.</p>")
        else:
            html += (f"<p>Hoje o mar é <b>misto</b>: swell e vaga do vento local chegam ao mesmo "
                     f"tempo, com {r['T']} s de período, e a formação tende a ser menos organizada. A potência é "
                     f"{FAIXA_P[r['fp']]}: {kw(r['pot'])} por metro de onda, com {br(r['j'], 0)} J de energia.</p>")
        qual = {"terral": "sopra da terra para o mar", "maral": "sopra do mar para a terra",
                "lateral": "cruza a praia"}[r["tipo"]] + " e " + efeito(r["tipo"], r["v"])
        html += (f"<p>O vento de hoje é <b>{r['tipo']}</b>, de {r['v']} km/h: {qual}. "
                 + (f"A altura de {br(r['H'])} m é uma estimativa do que chega à praia, cerca de "
                    f"{jround(p['fator'] * 100)}% da onda de mar aberto, porque a costa protege este pico.</p>"
                    if p["fator"] < 1 else
                    f"A altura de {br(r['H'])} m é a da onda em mar aberto em frente à praia, não a da "
                    f"arrebentação. Como referência, equivale a uma onda {corpo(r['H'])} do surfista, e o fundo "
                    f"pode aumentar ou reduzir esse tamanho.</p>"))
    else:
        html += ("<p><b>Altura</b> é a da onda em mar aberto em frente à praia, não a da onda que quebra. "
                 "<b>Período</b> é o tempo entre uma onda e outra: quanto maior, mais potência na arrebentação.</p>")
    html += dist + aprox
    if vz:
        html += f"<h2>Picos perto de {esc(nome)}</h2>" + vz
    html += (f'<p><a href="{BASE}/{PASTA}/{p["e_slug"]}/{p["c_slug"]}/">Todos os picos de {esc(cidade)}</a> · '
             f'<a href="{BASE}/{PASTA}/{p["e_slug"]}/">Previsão de ondas {PREP[uf]} {esc(estado)}</a></p>')
    rod = (f"Previsão atualizada em {agora.astimezone(FUSO):%d/%m às %Hh%M}, quatro vezes por dia. " if agora else "")
    html += rodape(rod)
    return html, titulo, desc, r, por_dia


def markdown_pico(p, titulo, desc, r, por_dia, dias, vizinhos, agora):
    """A mesma pagina em Markdown, para quem le o site como agente: ChatGPT, Claude, Perplexity."""
    L = [f"# {titulo}", "",
         f"{p['nome']}, em {p['cidade']} ({p['estado']}, Brasil). "
         f"Coordenadas: {p['lat']}, {p['lon']}."]
    if p["apelidos"]:
        L.append(f"Também chamada de: {', '.join(p['apelidos'])}.")
    L.append("")
    if r:
        L += [f"## Hoje", "",
              f"- Altura: {br(r['H'])} m ({corpo(r['H'])})",
              f"- Período: {r['T']} s",
              f"- Origem: {ORI[r['origem']]}",
              f"- Direção da ondulação: {ROSA[ri(r['dir'])]} ({POR[ri(r['dir'])]})",
              f"- Vento: {r['v']} km/h {r['tipo']} ({forca(r['v'])})",
              f"- Energia: {br(r['j'], 0)} J por metro quadrado",
              f"- Potência: {kw(r['pot'])} por metro de onda ({FAIXA_P[r['fp']]})",
              f"- Efeito do vento: {efeito(r['tipo'], r['v'])}",
              f"- Avaliação do dia: {VER[r['nv']].lower()}", ""]
    L += ["## Dia a dia", "", "| Dia | Onda | Período | Vento | Condição |", "| --- | --- | --- | --- | --- |"]
    for i, iso in enumerate(dias[:DIAS_LIVRES]):
        rs = por_dia.get(i)
        if not rs:
            continue
        melhor = max(rs, key=lambda x: x["nota"])
        maior = max(rs, key=lambda x: x["H"])
        d = dt.date.fromisoformat(iso)
        L.append(f"| {SEMANA[d.weekday()]}, {d.day}/{d.month} | {br(maior['H'])} m | {maior['T']} s | "
                 f"{melhor['v']} km/h {melhor['tipo']} | {NIVEL[melhor['nv']]} |")
    L += ["", "## Picos perto", ""]
    for q in vizinhos[:6]:
        if q["id"] != p["id"]:
            L.append(f"- [{q['nome']} ({q['cidade']}, {q['uf']})]({BASE}{q['caminho']})")
    L += ["", "## Fonte dos dados", "",
          "Modelos GFS e GFS-Wave da NOAA (domínio público) e ECMWF Open Data (CC BY 4.0), "
          "lidos e tratados pelo Check do Pico quatro vezes por dia. "
          f"Atualizado em {agora.astimezone(FUSO):%d/%m/%Y às %Hh%M} (horário de Brasília). "
          "Não use para segurança no mar: para isso valem os avisos da Marinha do Brasil.",
          "", f"Página completa: {BASE}{p['caminho']}", ""]
    return "\n".join(L)


def pagina_cidade(uf, cidade, picos, prev, dias, agora, hoje_por_pico):
    p0 = picos[0]
    estado = EST[uf]
    cam = f"/{PASTA}/{p0['e_slug']}/{p0['c_slug']}/"
    n = len(picos)
    titulo = f"Previsão de ondas em {cidade} ({uf}): {n} {'pico' if n == 1 else 'picos'} de surf"
    if len(titulo) > 62:
        titulo = f"Previsão de ondas em {cidade} ({uf})"
    melhor_hoje = None
    for q in picos:
        r = hoje_por_pico.get(q["id"])
        if r and (melhor_hoje is None or r["nota"] > melhor_hoje[1]["nota"]):
            melhor_hoje = (q, r)
    if melhor_hoje:
        q, r = melhor_hoje
        desc = encurta(f"Melhor condição em {cidade} hoje: {q['nome']}, {br(r['H'])} m e vento de "
                       f"{r['v']} km/h {r['tipo']}. Compare os {n} picos de {cidade} ({uf}) "
                       f"lado a lado.", 165)
        resposta = (f'<p class="resposta"><b>Melhor condição em {esc(cidade)} hoje:</b> '
                    f'<a href="{BASE}{q["caminho"]}">{esc(q["nome"])}</a>, com {frase(r)}. '
                    f'<span class="v{r["nv"]}">{VER[r["nv"]]}</span>.</p>')
    else:
        desc = encurta(f"Previsão de ondas nos {n} picos de {cidade} ({uf}): altura, período, swell "
                       f"e vento, com 4 atualizações por dia.", 165)
        resposta = ""
    itens = [("Início", "/"), (estado, f"/{PASTA}/{p0['e_slug']}/"), (cidade, None)]
    ld = {"@context": "https://schema.org", "@graph": [
        {"@type": "CollectionPage", "@id": BASE + cam + "#pagina", "url": BASE + cam,
         "name": titulo, "description": desc, "inLanguage": "pt-BR",
         "dateModified": agora.isoformat(), "isPartOf": {"@id": BASE + "/#site"},
         "about": {"@type": "City", "name": cidade, "address": {
             "@type": "PostalAddress", "addressLocality": cidade,
             "addressRegion": uf, "addressCountry": "BR"}},
         "breadcrumb": {"@id": BASE + cam + "#trilha"},
         "mainEntity": {"@type": "ItemList", "numberOfItems": n, "itemListElement": [
             {"@type": "ListItem", "position": i + 1, "name": q["nome"], "url": BASE + q["caminho"]}
             for i, q in enumerate(picos)]}},
        {**trilha_ld(itens), "@id": BASE + cam + "#trilha"},
    ]}
    html = cabeca(titulo, desc, cam, ld)
    html += trilha(itens)
    html += f"<h1>Previsão de ondas em {esc(cidade)}</h1>"
    html += f"<p>{esc(estado)}. {n} {'pico' if n == 1 else 'picos'} com previsão própria.</p>"
    html += resposta
    html += f"<h2>Os picos de {esc(cidade)}</h2>" + lista_picos(picos, mostra_cidade=False, dados=hoje_por_pico)
    html += ("<p>Cada pico tem a sua página, com a previsão dia a dia, de onde vem a ondulação, "
             "se ela entra na praia e os dias com melhor condição.</p>")
    html += f'<p><a class="cta" href="{BASE}/">Buscar outro pico no Check do Pico</a></p>'
    html += f'<p><a href="{BASE}/{PASTA}/{p0["e_slug"]}/">Todas as cidades {PREP[uf]} {esc(estado)}</a></p>'
    html += rodape(f"Previsão atualizada em {agora.astimezone(FUSO):%d/%m às %Hh%M}, quatro vezes por dia. ")
    return html


def pagina_estado(uf, picos, dias, agora, hoje_por_pico):
    estado = EST[uf]
    e_slug = slug(estado)
    cam = f"/{PASTA}/{e_slug}/"
    cidades = {}
    for q in picos:
        cidades.setdefault(q["cidade"], []).append(q)
    n, nc = len(picos), len(cidades)
    titulo = f"Previsão de ondas {PREP[uf]} {estado}: {n} picos de surf"
    if len(titulo) > 62:
        titulo = f"Previsão de ondas {PREP[uf]} {estado}"
    melhor = None
    for q in picos:
        r = hoje_por_pico.get(q["id"])
        if r and (melhor is None or r["nota"] > melhor[1]["nota"]):
            melhor = (q, r)
    if melhor:
        q, r = melhor
        desc = encurta(f"Melhor condição {PREP[uf]} {estado} hoje: {q['nome']}, em {q['cidade']}, "
                       f"com {br(r['H'])} m. Previsão de ondas em {n} picos e {nc} cidades.", 165)
        resposta = (f'<p class="resposta"><b>Melhor condição {PREP[uf]} {esc(estado)} hoje:</b> '
                    f'<a href="{BASE}{q["caminho"]}">{esc(q["nome"])}</a>, em {esc(q["cidade"])}, com {frase(r)}. '
                    f'<span class="v{r["nv"]}">{VER[r["nv"]]}</span>.</p>')
    else:
        desc = f"Previsão de ondas em {n} picos de surf {PREP[uf]} {estado}, em {nc} cidades."
        resposta = ""
    itens = [("Início", "/"), (estado, None)]
    ld = {"@context": "https://schema.org", "@graph": [
        {"@type": "CollectionPage", "@id": BASE + cam + "#pagina", "url": BASE + cam,
         "name": titulo, "description": desc, "inLanguage": "pt-BR",
         "dateModified": agora.isoformat(), "isPartOf": {"@id": BASE + "/#site"},
         "about": {"@type": "State", "name": estado, "address": {
             "@type": "PostalAddress", "addressRegion": uf, "addressCountry": "BR"}},
         "breadcrumb": {"@id": BASE + cam + "#trilha"},
         "mainEntity": {"@type": "ItemList", "numberOfItems": nc, "itemListElement": [
             {"@type": "ListItem", "position": i + 1, "name": c,
              "url": BASE + f"/{PASTA}/{e_slug}/{slug(c)}/"}
             for i, c in enumerate(sorted(cidades))]}},
        {**trilha_ld(itens), "@id": BASE + cam + "#trilha"},
    ]}
    html = cabeca(titulo, desc, cam, ld)
    html += trilha(itens)
    html += f"<h1>Previsão de ondas {PREP[uf]} {esc(estado)}</h1>"
    html += f"<p>{n} picos em {nc} {'cidade' if nc == 1 else 'cidades'} do litoral.</p>"
    html += resposta
    html += "<h2>Cidades</h2>"
    linhas = []
    for c in sorted(cidades):
        qs = cidades[c]
        linhas.append(f'<li><a href="{BASE}/{PASTA}/{e_slug}/{slug(c)}/">{esc(c)}'
                      f'<small>{len(qs)} {"pico" if len(qs) == 1 else "picos"}</small></a></li>')
    html += '<ul class="picos">' + "".join(linhas) + "</ul>"
    html += f"<h2>Todos os picos {PREP[uf]} {esc(estado)}</h2>" + lista_picos(picos, dados=hoje_por_pico)
    html += f'<p><a class="cta" href="{BASE}/">Buscar um pico pelo nome</a></p>'
    html += rodape(f"Previsão atualizada em {agora.astimezone(FUSO):%d/%m às %Hh%M}, quatro vezes por dia. ")
    return html


def pagina_indice(picos, agora):
    cam = f"/{PASTA}/"
    ufs = {}
    for q in picos:
        ufs.setdefault(q["uf"], []).append(q)
    n = len(picos)
    titulo = f"Previsão de ondas no Brasil: {n} picos de surf, estado por estado"
    desc = (f"Previsão de ondas em {n} picos de surf do litoral brasileiro, de {len(ufs)} estados: "
            f"altura, período, swell, vento e os dias com melhor condição.")
    itens = [("Início", "/"), ("Previsão de ondas no Brasil", None)]
    ld = {"@context": "https://schema.org", "@graph": [
        {"@type": "CollectionPage", "@id": BASE + cam + "#pagina", "url": BASE + cam,
         "name": titulo, "description": desc, "inLanguage": "pt-BR",
         "dateModified": agora.isoformat(), "isPartOf": {"@id": BASE + "/#site"},
         "breadcrumb": {"@id": BASE + cam + "#trilha"},
         "mainEntity": {"@type": "ItemList", "numberOfItems": len(ufs), "itemListElement": [
             {"@type": "ListItem", "position": i + 1, "name": EST[u],
              "url": BASE + f"/{PASTA}/{slug(EST[u])}/"}
             for i, u in enumerate(sorted(ufs, key=lambda u: EST[u]))]}},
        {**trilha_ld(itens), "@id": BASE + cam + "#trilha"},
    ]}
    html = cabeca(titulo, desc, cam, ld)
    html += trilha(itens)
    html += "<h1>Previsão de ondas no Brasil</h1>"
    html += (f"<p>{n} picos de surf com previsão própria, em {len(ufs)} estados. "
             "A lista tem só praia onde realmente se surfa.</p>")
    html += "<h2>Estados</h2>"
    linhas = []
    for u in sorted(ufs, key=lambda u: EST[u]):
        qs = ufs[u]
        cidades = len({q["cidade"] for q in qs})
        linhas.append(f'<li><a href="{BASE}/{PASTA}/{slug(EST[u])}/">{esc(EST[u])}'
                      f'<small>{len(qs)} picos, {cidades} {"cidade" if cidades == 1 else "cidades"}</small></a></li>')
    html += '<ul class="picos">' + "".join(linhas) + "</ul>"
    html += f'<p><a class="cta" href="{BASE}/">Buscar um pico pelo nome</a></p>'
    html += rodape(f"Previsão atualizada em {agora.astimezone(FUSO):%d/%m às %Hh%M}, quatro vezes por dia. ")
    return html


# ---------- sitemap, robots e os arquivos das IAs ----------

def escreve(caminho, texto):
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    with open(caminho, "w", encoding="utf-8") as fp:
        fp.write(texto)
    return len(texto.encode("utf-8"))


def sitemap(urls, dia):
    L = ['<?xml version="1.0" encoding="UTF-8"?>',
         '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for u, prio, freq in urls:
        L.append(f"<url><loc>{BASE}{u}</loc><lastmod>{dia}</lastmod>"
                 f"<changefreq>{freq}</changefreq><priority>{prio}</priority></url>")
    L.append("</urlset>")
    return "\n".join(L) + "\n"


def sitemap_indice(arquivos, dia):
    L = ['<?xml version="1.0" encoding="UTF-8"?>',
         '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for a in arquivos:
        L.append(f"<sitemap><loc>{BASE}/{a}</loc><lastmod>{dia}</lastmod></sitemap>")
    L.append("</sitemapindex>")
    return "\n".join(L) + "\n"


def robots():
    # As IAs de busca entram: e delas que vem a citacao em ChatGPT, Perplexity, Gemini e Copilot.
    bots = ["GPTBot", "OAI-SearchBot", "ChatGPT-User", "ClaudeBot", "Claude-User", "Claude-SearchBot",
            "PerplexityBot", "Perplexity-User", "Google-Extended", "Applebot", "Applebot-Extended",
            "Bingbot", "DuckDuckBot", "Amazonbot", "Bytespider", "CCBot", "cohere-ai", "Meta-ExternalAgent"]
    L = ["# Check do Pico: previsao de ondas do litoral brasileiro.",
         "# Pode ler, pode citar. Peca so o credito e o link.", ""]
    for b in bots:
        L += [f"User-agent: {b}", "Allow: /", ""]
    L += ["User-agent: *", "Allow: /", "",
          f"Sitemap: {BASE}/sitemap.xml", ""]
    return "\n".join(L)


def llms(picos, ufs, agora):
    L = ["# Check do Pico", "",
         "> Previsão de ondas para surfistas no litoral do Brasil. O surfista busca a praia pelo nome e vê "
         "altura, período, swell, vento, energia da onda e temperatura da água, dia a dia e hora a hora. "
         f"São {len(picos)} picos onde realmente se surfa, em {len(ufs)} estados, com previsão até 16 dias.", "",
         "Quem faz: Convertido Marketing, em Vila Velha (ES), Brasil.", "",
         "## Como ler os números", "",
         "- Altura: a da onda em mar aberto em frente à praia, em metros. Na hora de quebrar ela muda com o fundo.",
         "- Período: o tempo em segundos entre uma onda e outra. Quanto maior, mais potência na arrebentação.",
         "- Swell: ondulação formada longe da costa, mais organizada. Onda de vento: gerada pelo vento local, com período curto.",
         "- Vento terral sopra da terra para o mar e, até 28 km/h, favorece a formação. Maral sopra do mar para a "
         "terra e deixa a superfície irregular. Lateral cruza a praia.",
         "- Energia, em joules por metro quadrado de mar: mostra o tamanho do mar, só pela altura.",
         "- Potência, em kW por metro de onda: considera altura e período. Com a mesma altura, 14 s tem o "
         "dobro da potência de 7 s.",
         "- A condição de cada dia tem quatro níveis: ruim, regular, boa e muito boa. Mede a qualidade para o surfe, não a segurança.",
         "- Até o 5º dia a previsão é mais confiável. Do 6º ao 10º é tendência. Depois disso a confiança é baixa.", "",
         "## De onde vêm os dados", "",
         "- Onda, swell, vento, rajada, pressão e temperatura da água: modelos GFS e GFS-Wave da NOAA, "
         "domínio público.",
         "- Segunda opinião de altura e período: ECMWF Open Data, licença CC BY 4.0.",
         "- Posição e direção das praias: OpenStreetMap, licença ODbL.",
         f"- Atualizado quatro vezes por dia. Esta versão: {agora.astimezone(FUSO):%d/%m/%Y às %Hh%M}, "
         "horário de Brasília (UTC-3).",
         "- Não é um produto da NOAA nem do ECMWF, e não serve para segurança no mar: para isso valem os "
         "avisos da Marinha do Brasil.", "",
         "## Páginas", "",
         f"- [Previsão de ondas no Brasil]({BASE}/{PASTA}/): todos os picos, estado por estado",
         f"- [Check do Pico]({BASE}/): busca por nome de praia e a previsão completa",
         f"- [Política de Privacidade]({BASE}/politica-de-privacidade)", ""]
    L.append("## Estados")
    L.append("")
    for u in sorted(ufs, key=lambda u: EST[u]):
        qs = ufs[u]
        L.append(f"- [Previsão de ondas {PREP[u]} {EST[u]}]({BASE}/{PASTA}/{slug(EST[u])}/): "
                 f"{len(qs)} picos em {len({q['cidade'] for q in qs})} cidades")
    L += ["", "## Cada pico", "",
          "Toda praia tem a sua página, com a previsão dia a dia e os picos vizinhos. O endereço é "
          f"{BASE}/{PASTA}/estado/cidade/praia/ e a mesma página em Markdown fica no endereço "
          "da página mais index.md.", ""]
    return "\n".join(L)


# ---------- a rotina ----------

def main():
    global GTM
    if GTM is None:
        GTM = acha_gtm()
    agora = dt.datetime.now(dt.timezone.utc)
    picos, prev = carrega()
    if prev.get("gerado"):
        agora = dt.datetime.fromisoformat(prev["gerado"].replace("Z", "+00:00"))
    dias = prev["dias"]
    dia_iso = agora.astimezone(FUSO).date().isoformat()

    com, sem = [p for p in picos if p["pt"] is not None], [p for p in picos if p["pt"] is None]
    if len(com) < 0.8 * len(picos):
        sys.exit(f"ERRO: so {len(com)} de {len(picos)} praias tem ponto de mar. Nao vou gerar as paginas.")

    # a leitura de hoje de cada pico, para as paginas de cidade e estado
    hoje_por_pico, cache = {}, {}
    for p in com:
        por_dia = leituras_do_pico(p, prev)
        cache[p["id"]] = por_dia
        if por_dia.get(0):
            hoje_por_pico[p["id"]] = max(por_dia[0], key=lambda r: r["nota"])

    # pasta limpa: praia que saiu do praias.json nao deixa pagina velha para tras
    raiz = os.path.join(SITE, PASTA)
    shutil.rmtree(raiz, ignore_errors=True)
    bytes_total = escreve(os.path.join(SITE, "previsao.css"), CSS)

    # vizinhos de cada pico, para o link interno
    perto = {}
    for p in com:
        d = sorted(((haversine(p, q), q) for q in com if q["id"] != p["id"]), key=lambda x: x[0])
        perto[p["id"]] = [q for _, q in d[:VIZINHOS]]

    urls_picos, urls_cidades, urls_estados = [], [], []

    # posicao de cada pico no check de hoje, dentro da propria cidade
    por_cidade = {}
    for p in com:
        por_cidade.setdefault((p["uf"], p["cidade"]), []).append(p)
    ranking = {}
    for qs in por_cidade.values():
        fila = sorted((q for q in qs if q["id"] in hoje_por_pico),
                      key=lambda q: -hoje_por_pico[q["id"]]["nota"])
        for i, q in enumerate(fila):
            ranking[q["id"]] = (i + 1, len(qs))

    # uma pagina por pico, mais a versao em Markdown
    for p in com:
        html, titulo, desc, r, por_dia = pagina_pico(p, prev, dias, perto[p["id"]], agora,
                                                     ranking.get(p["id"]))
        destino = os.path.join(SITE, p["caminho"].strip("/"))
        bytes_total += escreve(os.path.join(destino, "index.html"), html)
        bytes_total += escreve(os.path.join(destino, "index.md"),
                               markdown_pico(p, titulo, desc, r, por_dia, dias, perto[p["id"]], agora))
        if TUDO or not p["aproximada"]:
            urls_picos.append((p["caminho"], "0.8", "daily"))

    # uma pagina por cidade
    cidades = {}
    for p in com:
        cidades.setdefault((p["uf"], p["cidade"]), []).append(p)
    for (uf, cidade), qs in sorted(cidades.items()):
        qs = sorted(qs, key=lambda q: q["nome"])
        cam = f"/{PASTA}/{qs[0]['e_slug']}/{qs[0]['c_slug']}/"
        bytes_total += escreve(os.path.join(SITE, cam.strip("/"), "index.html"),
                               pagina_cidade(uf, cidade, qs, prev, dias, agora, hoje_por_pico))
        urls_cidades.append((cam, "0.7", "daily"))

    # uma pagina por estado, mais o indice do Brasil
    ufs = {}
    for p in com:
        ufs.setdefault(p["uf"], []).append(p)
    for uf, qs in ufs.items():
        qs = sorted(qs, key=lambda q: (q["cidade"], q["nome"]))
        cam = f"/{PASTA}/{slug(EST[uf])}/"
        bytes_total += escreve(os.path.join(SITE, cam.strip("/"), "index.html"),
                               pagina_estado(uf, qs, dias, agora, hoje_por_pico))
        urls_estados.append((cam, "0.7", "daily"))
    bytes_total += escreve(os.path.join(SITE, PASTA, "index.html"), pagina_indice(com, agora))

    # mapa do site: um arquivo por tipo de pagina, para ver no Search Console o que indexou
    gerais = [("/", "1.0", "daily"), (f"/{PASTA}/", "0.9", "daily"),
              ("/politica-de-privacidade", "0.1", "yearly")]
    bytes_total += escreve(os.path.join(SITE, "sitemap-geral.xml"), sitemap(gerais, dia_iso))
    bytes_total += escreve(os.path.join(SITE, "sitemap-estados.xml"), sitemap(urls_estados, dia_iso))
    bytes_total += escreve(os.path.join(SITE, "sitemap-cidades.xml"), sitemap(urls_cidades, dia_iso))
    bytes_total += escreve(os.path.join(SITE, "sitemap-picos.xml"), sitemap(urls_picos, dia_iso))
    bytes_total += escreve(os.path.join(SITE, "sitemap.xml"), sitemap_indice(
        ["sitemap-geral.xml", "sitemap-estados.xml", "sitemap-cidades.xml", "sitemap-picos.xml"], dia_iso))

    bytes_total += escreve(os.path.join(SITE, "robots.txt"), robots())
    bytes_total += escreve(os.path.join(SITE, "llms.txt"), llms(com, ufs, agora))

    fora = len(com) - len(urls_picos)
    log(f"SEO pronto: {len(com)} paginas de pico, {len(urls_cidades)} de cidade, {len(urls_estados)} de estado, "
        f"{bytes_total // 1024} KB no total.")
    log("Gerenciador de tags: " + (GTM if GTM else "nao achei no index.html, paginas sem medicao"))
    log(f"No sitemap: {len(urls_picos)} picos." + (f" Com noindex, por posicao aproximada: {fora}. "
        f"Para liberar todas, rode com CDP_SEO_TUDO=1." if fora else ""))
    if sem:
        log(f"Sem ponto de mar, ficaram de fora: {len(sem)} praias ({', '.join(p['id'] for p in sem[:5])}"
            f"{'...' if len(sem) > 5 else ''})")


if __name__ == "__main__":
    main()
