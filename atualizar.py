#!/usr/bin/env python3
"""Check do Pico: busca a previsao oficial e grava site/dados/previsao.json.

Fontes (todas abertas):
  NOAA GFS-Wave e GFS (dominio publico): onda, swell, vaga, vento, rajada, pressao e agua.
  ECMWF Open Data (CC BY 4.0): altura e periodo do modelo europeu, so para comparar.

Baixa apenas os pedacos necessarios de cada arquivo. Se algo essencial falhar, o programa
para com erro e o site no ar continua com a ultima previsao boa.
"""
import datetime as dt
import json
import math
import os
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import eccodes
import numpy as np

AQUI = os.path.dirname(os.path.abspath(__file__))
PRAIAS = os.path.join(AQUI, "site", "praias.json")
SAIDA = os.path.join(AQUI, "site", "dados", "previsao.json")
SAIDA_HORAS = os.path.join(AQUI, "site", "dados", "horas")

# Duas copias oficiais do mesmo acervo da NOAA. Se a primeira falhar, tenta a segunda.
NOAA = os.environ.get(
    "NOAA_BASES",
    "https://noaa-gfs-bdp-pds.s3.amazonaws.com,https://storage.googleapis.com/global-forecast-system",
).split(",")
ECMWF = os.environ.get(
    "ECMWF_BASES",
    "https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com,https://data.ecmwf.int/forecasts",
).split(",")

FUSO = dt.timezone(dt.timedelta(hours=-3))  # horario de Brasilia
HORAS_UTC = (12, 18)  # 9h e 15h em Brasilia: as leituras completas, do resumo de cada dia
PASSO_H = 3  # de 3 em 3 horas: o grafico de hora em hora do dia aberto
ALCANCE_H = 384  # 16 dias
KM_MAX = 60  # distancia maxima entre a praia e o ponto de mar
NO = 1.943844  # m/s para nos

# nome interno: (parametro, nivel) como aparecem no indice da NOAA
ONDA = {
    "H": ("HTSGW", "surface"), "T": ("PERPW", "surface"), "D": ("DIRPW", "surface"),
    "sH": ("SWELL", "1 in sequence"), "sT": ("SWPER", "1 in sequence"), "sD": ("SWDIR", "1 in sequence"),
    "vH": ("WVHGT", "surface"), "vT": ("WVPER", "surface"), "vD": ("WVDIR", "surface"),
}
AR = {
    "u": ("UGRD", "10 m above ground"), "v": ("VGRD", "10 m above ground"),
    "raj": ("GUST", "surface"), "p": ("PRMSL", "mean sea level"),
}
AGUA = {"agua": ("TMP", "surface"), "terra": ("LAND", "surface")}

# Nos horarios entre uma leitura completa e outra vem so o que o grafico mostra: forca da onda e do vento.
ONDA_H = {k: ONDA[k] for k in ("H", "T", "D", "vH")}
AR_H = {k: AR[k] for k in ("u", "v", "raj")}


def log(*a):
    print(*a, flush=True)


def baixa(url, faixa=None, tentativas=4):
    """Le uma URL, ou so os bytes da faixa pedida. Devolve None se o arquivo nao existe."""
    cab = {"User-Agent": "check-do-pico (github actions)"}
    if faixa:
        cab["Range"] = f"bytes={faixa[0]}-{'' if faixa[1] is None else faixa[1]}"
    erro = None
    for n in range(tentativas):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=cab), timeout=60) as r:
                if faixa and r.status != 206:
                    raise OSError(f"o servidor ignorou a faixa pedida ({r.status})")
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (403, 404):
                return None
            erro = e
        except Exception as e:  # rede instavel: tenta de novo
            erro = e
        time.sleep(2 * 2**n)
    raise RuntimeError(f"falha ao baixar {url}: {erro}")


def le_indice(txt):
    """Indice da NOAA: 'n:byte:d=AAAAMMDDHH:PARAMETRO:nivel:previsao:' por linha."""
    ls = [x.split(":") for x in txt.decode().splitlines() if x.count(":") >= 5]
    ini = [int(x[1]) for x in ls]
    maiores = sorted(set(ini))
    prox = dict(zip(maiores, maiores[1:]))
    saida = {}
    for x, b in zip(ls, ini):
        chave = (x[3], x[4])
        if chave in saida:
            continue
        fim = prox.get(b)
        saida[chave] = (b, None if fim is None else fim - 1)
    return saida


TRAVA = threading.Lock()  # o decodificador roda um por vez


class Campo:
    """Um campo global em grade regular, ja decodificado."""

    def __init__(self, dados):
        with TRAVA:
            self._abre(dados)

    def _abre(self, dados):
        h = eccodes.codes_new_from_message(dados)
        try:
            g = lambda k: eccodes.codes_get(h, k)
            self.ni, self.nj = int(g("Ni")), int(g("Nj"))
            self.la0 = float(g("latitudeOfFirstGridPointInDegrees"))
            self.lo0 = float(g("longitudeOfFirstGridPointInDegrees"))
            self.di = float(g("iDirectionIncrementInDegrees"))
            self.dj = float(g("jDirectionIncrementInDegrees")) * (1 if int(g("jScansPositively")) else -1)
            eccodes.codes_set(h, "missingValue", 9.999e20)
            v = np.asarray(eccodes.codes_get_values(h), dtype="float64").reshape(self.nj, self.ni)
            self.v = np.where(np.abs(v) > 9e19, np.nan, v)
        finally:
            eccodes.codes_release(h)

    def ij(self, lat, lon):
        i = np.round(((np.asarray(lon) - self.lo0) % 360) / self.di).astype(int) % self.ni
        j = np.clip(np.round((np.asarray(lat) - self.la0) / self.dj).astype(int), 0, self.nj - 1)
        return j, i

    def em(self, lat, lon):
        return self.v[self.ij(lat, lon)]


def arq_onda(base, r, f):
    return f"{base}/gfs.{r:%Y%m%d}/{r:%H}/wave/gridded/gfswave.t{r:%H}z.global.0p25.f{f:03d}.grib2"


def arq_ar(base, r, f):
    return f"{base}/gfs.{r:%Y%m%d}/{r:%H}/atmos/gfs.t{r:%H}z.pgrb2.0p25.f{f:03d}"


def acha_rodada(agora):
    """A rodada mais nova que ja esta completa, ate 16 dias a frente."""
    r = agora.replace(minute=0, second=0, microsecond=0)
    r -= dt.timedelta(hours=r.hour % 6)
    for _ in range(8):
        for base in NOAA:
            try:
                if baixa(arq_onda(base, r, ALCANCE_H) + ".idx", tentativas=2) and baixa(
                    arq_ar(base, r, ALCANCE_H) + ".idx", tentativas=2
                ):
                    return r, base
            except RuntimeError as e:
                log("  aviso:", e)
        log(f"  rodada {r:%d/%m %Hz} ainda incompleta")
        r -= dt.timedelta(hours=6)
    sys.exit("ERRO: nenhuma rodada completa da NOAA nas ultimas 48 horas")


def campos(url, quero, obrigatorio=True):
    """Baixa e decodifica so os parametros pedidos de um arquivo da NOAA."""
    idx = baixa(url + ".idx")
    if idx is None:
        if obrigatorio:
            raise RuntimeError(f"indice nao encontrado: {url}.idx")
        return {}
    onde = le_indice(idx)
    out = {}
    for nome, chave in quero.items():
        if chave not in onde:
            if obrigatorio:
                raise RuntimeError(f"{chave} nao esta em {url}")
            continue
        dados = baixa(url, onde[chave])
        if dados is None:
            raise RuntimeError(f"nao encontrado: {url}")
        out[nome] = Campo(dados)
    return out


def km(la1, lo1, la2, lo2):
    return 111.2 * np.hypot(la2 - la1, (lo2 - lo1) * np.cos(np.radians(la1)))


def escolhe_pontos(praias, h_ini, h_fim):
    """Para cada praia, o ponto de mar valido mais perto, de preferencia na frente dela."""
    vale = ~np.isnan(h_ini.v) & ~np.isnan(h_fim.v)
    pontos, onde, sem = [], {}, []
    n = int(math.ceil(KM_MAX / 111.2 / h_ini.di)) + 1
    for p in praias:
        j0, i0 = h_ini.ij(p["lat"], p["lon"])
        melhor = None
        for dj in range(-n, n + 1):
            for di in range(-n, n + 1):
                j, i = int(j0) + dj, (int(i0) + di) % h_ini.ni
                if not (0 <= j < h_ini.nj) or not vale[j, i]:
                    continue
                la = h_ini.la0 + j * h_ini.dj
                lo = (h_ini.lo0 + i * h_ini.di + 180) % 360 - 180
                d = float(km(p["lat"], p["lon"], la, lo))
                if d > KM_MAX:
                    continue
                az = math.degrees(math.atan2((lo - p["lon"]) * math.cos(math.radians(p["lat"])), la - p["lat"])) % 360
                fora = abs((az - p["olha"] + 180) % 360 - 180)
                nota = d + (25 if fora > 100 and d > 8 else 0)
                if melhor is None or nota < melhor[0]:
                    melhor = (nota, round(la, 3), round(lo, 3), d)
        if not melhor:
            sem.append(p["id"])
            continue
        c = (melhor[1], melhor[2])
        if c not in pontos:
            pontos.append(c)
        onde[p["id"]] = [pontos.index(c), round(melhor[3])]
    return pontos, onde, sem


def temperatura(c, LA, LO):
    """Temperatura da agua: usa so celulas que o modelo do tempo tambem trata como mar."""
    t = np.where(c["terra"].v > 0.5, np.nan, c["agua"].v) - 273.15
    out = []
    for la, lo in zip(LA, LO):
        j, i = c["agua"].ij(la, lo)
        val = None
        for r in range(0, 5):
            js = np.clip(np.arange(j - r, j + r + 1), 0, t.shape[0] - 1)
            viz = t[np.ix_(js, np.arange(i - r, i + r + 1) % t.shape[1])]
            if np.isfinite(viz).any():
                val = round(float(np.nanmean(viz)))
                break
        out.append(val)
    return out


def europeu(r, passos, LA, LO):
    """Altura e periodo de pico do ECMWF as 9h de cada dia. Opcional: se falhar, segue sem."""
    for volta in range(4):
        e = (r - dt.timedelta(hours=r.hour % 12)) - dt.timedelta(hours=12 * volta)
        for base in ECMWF:
            nome = lambda h: f"{base}/{e:%Y%m%d}/{e:%H}z/ifs/0p25/wave/{e:%Y%m%d%H}0000-{h}h-wave-fc"
            try:
                if not baixa(nome(240) + ".index", tentativas=1):
                    continue
                out = {}

                def um(t):
                    h = int((t - e).total_seconds() // 3600)
                    if h < 0 or h > 360:
                        return
                    txt = baixa(nome(h) + ".index", tentativas=2)
                    if not txt:
                        return
                    par = {}
                    for ln in txt.decode().splitlines():
                        d = json.loads(ln)
                        if d.get("param") in ("swh", "pp1d") and d.get("type", "fc") == "fc":
                            par[d["param"]] = (d["_offset"], d["_offset"] + d["_length"] - 1)
                    if len(par) < 2:
                        return
                    res = []
                    for k in ("swh", "pp1d"):
                        c = Campo(baixa(nome(h) + ".grib2", par[k]))
                        v = c.em(LA, LO)
                        for k2 in np.flatnonzero(np.isnan(v)):  # perto da costa: vizinho com mar
                            j, i = c.ij(LA[k2], LO[k2])
                            viz = c.v[np.ix_(np.clip([j - 1, j, j + 1], 0, c.nj - 1), np.array([i - 1, i, i + 1]) % c.ni)]
                            if np.isfinite(viz).any():
                                v[k2] = np.nanmean(viz)
                        res.append(v)
                    out[t] = res

                with ThreadPoolExecutor(4) as ex:
                    list(ex.map(um, [t for t in passos if t.hour == 12]))
                if out:
                    return e, out
            except Exception as x:
                log("  aviso, modelo europeu:", x)
    return None, {}


def main():
    t0 = time.time()
    praias = json.load(open(PRAIAS, encoding="utf-8"))
    agora = dt.datetime.now(dt.timezone.utc)
    if os.environ.get("AGORA"):  # so para testes
        agora = dt.datetime.fromisoformat(os.environ["AGORA"])
    r, base = acha_rodada(agora)
    log(f"Rodada da NOAA: {r:%d/%m/%Y %H} UTC, em {base}")

    todos = [r + dt.timedelta(hours=f) for f in range(0, ALCANCE_H + 1, PASSO_H)]
    passos = [t for t in todos if t.hour in HORAS_UTC]
    f_de = lambda t: int((t - r).total_seconds() // 3600)

    h_ini = campos(arq_onda(base, r, f_de(passos[0])), {"H": ONDA["H"]})["H"]
    h_fim = campos(arq_onda(base, r, f_de(passos[-1])), {"H": ONDA["H"]})["H"]
    pontos, onde, sem = escolhe_pontos(praias, h_ini, h_fim)
    LA, LO = np.array([p[0] for p in pontos]), np.array([p[1] for p in pontos])
    log(f"{len(praias)} praias em {len(pontos)} pontos de mar; sem ponto perto: {len(sem)} {sem[:8]}")
    if len(onde) < 0.9 * len(praias):
        sys.exit("ERRO: praias demais sem ponto de previsao, algo mudou no arquivo da NOAA")

    def um_passo(t):
        f, cheio = f_de(t), t.hour in HORAS_UTC
        o = campos(arq_onda(base, r, f), ONDA if cheio else ONDA_H)
        a = campos(arq_ar(base, r, f), AR if cheio else AR_H)
        return t, {k: c.em(LA, LO) for k, c in {**o, **a}.items()}

    with ThreadPoolExecutor(int(os.environ.get("BAIXAR_JUNTO", "6"))) as ex:
        dados = dict(ex.map(um_passo, todos))
    log(f"{len(dados)} horarios lidos, {len(passos)} deles completos, em {time.time() - t0:.0f} s")

    # agua: do primeiro horario que tiver os dois campos
    agua = [None] * len(pontos)
    try:
        agua = temperatura(campos(arq_ar(base, r, f_de(passos[0])), AGUA), LA, LO)
    except Exception as x:
        log("  aviso, temperatura da agua:", x)

    eu_r, eu = (None, {})
    if os.environ.get("SEM_ECMWF") != "1":
        eu_r, eu = europeu(r, passos, LA, LO)
    log("Modelo europeu:", f"rodada {eu_r:%d/%m %H} UTC, {len(eu)} dias" if eu_r else "indisponivel nesta rodada")

    dias = sorted({t.astimezone(FUSO).date().isoformat() for t in passos})

    def num(x, casas=0):
        x = float(x)
        if not math.isfinite(x):
            return None
        return round(x, casas) if casas else int(round(x))

    leituras, buracos = [], 0
    for k in range(len(pontos)):
        linhas = []
        for t in passos:
            d = {n: v[k] for n, v in dados[t].items()}
            if not all(math.isfinite(d[n]) for n in ("H", "T", "D", "u", "v")):
                buracos += 1
                continue
            loc = t.astimezone(FUSO)
            vel = math.hypot(d["u"], d["v"]) * NO
            vem = math.degrees(math.atan2(-d["u"], -d["v"])) % 360
            s, w, e = num(d["sH"], 1), num(d["vH"], 1), eu.get(t)
            linhas.append([
                dias.index(loc.date().isoformat()), loc.hour,
                num(d["H"], 1), num(d["D"]) % 360, num(d["T"]),
                s, None if s is None else num(d["sD"]), None if s is None else num(d["sT"]),
                w, None if w is None else num(d["vD"]), None if w is None else num(d["vT"]),
                round(vel, 1), num(max(d["raj"] * NO, vel), 1) if math.isfinite(d["raj"]) else None, num(vem) % 360,
                num(d["p"] / 100),
                None if e is None else num(e[0][k], 1), None if e is None else num(e[1][k]),
            ])
        leituras.append(linhas)

    # conferencias: melhor nao publicar do que publicar numero errado
    todas = [x for ls in leituras for x in ls]
    if len(todas) < 0.95 * len(pontos) * len(passos):
        sys.exit(f"ERRO: faltam leituras demais ({buracos} buracos)")
    hs, vs, ps = [x[2] for x in todas], [x[11] for x in todas], [x[14] for x in todas if x[14]]
    if not (0 <= min(hs) and max(hs) < 15 and 0.2 < np.median(hs) < 5):
        sys.exit(f"ERRO: altura de onda fora do esperado ({min(hs)} a {max(hs)} m)")
    if max(vs) > 120 or not (960 < min(ps) and max(ps) < 1060):
        sys.exit("ERRO: vento ou pressao fora do esperado")

    # Grafico de hora em hora: um arquivo por ponto de mar, leve, baixado so quando a pessoa abre o pico.
    quadro = {d: i for i, d in enumerate(dias)}
    horas, fora = [], 0
    for k in range(len(pontos)):
        linhas = []
        for t in todos:
            loc = t.astimezone(FUSO)
            i = quadro.get(loc.date().isoformat())
            if i is None:  # ponta de dia que o resumo nao cobre
                continue
            d = {n: v[k] for n, v in dados[t].items()}
            if not all(math.isfinite(d[n]) for n in ("H", "T", "D", "u", "v")):
                fora += 1
                continue
            vel = math.hypot(d["u"], d["v"]) * NO
            vem = math.degrees(math.atan2(-d["u"], -d["v"])) % 360
            linhas.append([
                i, loc.hour, num(d["H"], 1), num(d["D"]) % 360, num(d["T"]), num(d["vH"], 1),
                round(vel, 1), num(max(d["raj"] * NO, vel), 1) if math.isfinite(d["raj"]) else None, num(vem) % 360,
            ])
        horas.append(linhas)
    cheias = min(len(x) for x in horas)
    if cheias < 0.9 * len(todos):
        sys.exit(f"ERRO: faltam horarios demais no grafico ({cheias} de {len(todos)}, {fora} buracos)")

    saida = {
        "v": 1,
        "passo": PASSO_H,
        "rodada": f"{r:%Y-%m-%dT%H:%M:%SZ}",
        "gerado": f"{agora:%Y-%m-%dT%H:%M:%SZ}",
        "ecmwf": None if not eu_r else f"{eu_r:%Y-%m-%dT%H:%M:%SZ}",
        "dias": dias,
        "pontos": [[la, lo, a] for (la, lo), a in zip(pontos, agua)],
        "praias": onde,
        "leituras": leituras,
    }
    os.makedirs(os.path.dirname(SAIDA), exist_ok=True)
    # a pasta das horas vai primeiro: assim o previsao.json nunca aponta para um grafico que nao existe
    novo = SAIDA_HORAS + ".novo"
    shutil.rmtree(novo, ignore_errors=True)
    os.makedirs(novo)
    kb = 0
    for k, linhas in enumerate(horas):
        arq = os.path.join(novo, f"{k}.json")
        with open(arq, "w", encoding="utf-8") as fp:
            json.dump({"r": saida["rodada"], "d": dias, "h": linhas}, fp, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        kb += os.path.getsize(arq)
    shutil.rmtree(SAIDA_HORAS, ignore_errors=True)
    os.replace(novo, SAIDA_HORAS)

    with open(SAIDA + ".novo", "w", encoding="utf-8") as fp:
        json.dump(saida, fp, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    os.replace(SAIDA + ".novo", SAIDA)
    log(f"Pronto: {len(dias)} dias, ondas de {min(hs)} a {max(hs)} m, {os.path.getsize(SAIDA) // 1024} KB")
    log(f"Hora em hora: {len(horas)} pontos, {cheias} horarios cada, {kb // 1024} KB no total ({kb // max(1, len(horas)) // 1024 or 1}~ KB por pico), {time.time() - t0:.0f} s")


if __name__ == "__main__":
    main()
