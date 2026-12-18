# -*- coding: utf-8 -*-
"""
PAINEL DA FAMÍLIA — versão Windows 7 + Firefox

Este programa roda sozinho a cada 5 minutos (Agendador de Tarefas).
Ele busca:
  - as agendas (Outlook, Google, iCloud — link ICS)
  - as manchetes dos jornais (RSS)
  - o clima (Open-Meteo, gratuito)
  - a agenda do colégio (portal com login e senha) — opcional
e grava a página  painel.html , que o Firefox mostra em tela cheia.

Tudo o que você precisa ajustar fica no arquivo  painel.ini .
Compatível com Python 3.8 (o último que roda no Windows 7).
"""

import configparser
import html
import json
import os
import sys
import traceback
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta

import certifi
import requests

PASTA = os.path.dirname(os.path.abspath(__file__))
ARQ_INI = os.path.join(PASTA, "painel.ini")
ARQ_HTML = os.path.join(PASTA, "painel.html")
ARQ_CEL = os.path.join(PASTA, "celular.html")
ARQ_CACHE = os.path.join(PASTA, "cache.json")
ARQ_LOG = os.path.join(PASTA, "painel.log")

# De quanto em quanto tempo cada fonte é buscada de novo (minutos)
VALIDADE = {"planilha": 5, "agenda": 5, "noticias": 15, "clima": 30, "escola": 60}

DIAS = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"]
DIAS_CURTOS = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]
MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho",
         "agosto", "setembro", "outubro", "novembro", "dezembro"]

CLIMA = {  # código WMO -> (ícone, descrição)
    0: ("☀️", "Céu limpo"), 1: ("🌤️", "Poucas nuvens"), 2: ("⛅", "Parcialmente nublado"),
    3: ("☁️", "Nublado"), 45: ("🌫️", "Neblina"), 48: ("🌫️", "Neblina"),
    51: ("🌦️", "Garoa"), 53: ("🌦️", "Garoa"), 55: ("🌦️", "Garoa forte"),
    61: ("🌧️", "Chuva fraca"), 63: ("🌧️", "Chuva"), 65: ("🌧️", "Chuva forte"),
    80: ("🌦️", "Pancadas"), 81: ("🌧️", "Pancadas"), 82: ("⛈️", "Pancadas fortes"),
    95: ("⛈️", "Trovoadas"), 96: ("⛈️", "Trovoadas"), 99: ("⛈️", "Trovoadas"),
}

SESSAO = requests.Session()
SESSAO.verify = certifi.where()   # certificados atualizados (o Windows 7 tem os antigos)
SESSAO.headers["User-Agent"] = (
    "Mozilla/5.0 (Windows NT 6.1; Win64; x64; rv:115.0) Gecko/20100101 Firefox/115.0")


# ---------------------------------------------------------------- utilidades
def log(msg):
    linha = "[%s] %s\n" % (datetime.now().strftime("%d/%m %H:%M"), msg)
    try:
        # mantém o log pequeno
        if os.path.exists(ARQ_LOG) and os.path.getsize(ARQ_LOG) > 200000:
            os.remove(ARQ_LOG)
        with open(ARQ_LOG, "a", encoding="utf-8") as f:
            f.write(linha)
    except OSError:
        pass


def ler_ini():
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.optionxform = str  # preserva maiúsculas nos nomes
    for cod in ("utf-8-sig", "cp1252"):   # o Bloco de Notas do Win7 salva em cp1252
        try:
            with open(ARQ_INI, encoding=cod) as f:
                cfg.read_file(f)
            return cfg
        except UnicodeDecodeError:
            cfg = configparser.ConfigParser(interpolation=None)
            cfg.optionxform = str
    raise SystemExit("Não consegui ler o painel.ini")


def ler_cache():
    try:
        with open(ARQ_CACHE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def gravar_atomico(caminho, conteudo):
    tmp = caminho + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(conteudo)
    os.replace(tmp, caminho)


def baixar(url):
    if url.startswith("webcal://"):
        url = "https://" + url[len("webcal://"):]
    if url.startswith("http"):
        r = SESSAO.get(url, timeout=40)
        r.raise_for_status()
        return r.content
    with open(url, "rb") as f:   # permite testar com arquivo local
        return f.read()


def vencido(cache, chave, tipo):
    item = cache.get(chave)
    if not item:
        return True
    idade = datetime.now() - datetime.fromisoformat(item["quando"])
    return idade > timedelta(minutes=VALIDADE[tipo])


def atualizar(cache, chave, tipo, funcao, avisos, nome):
    """Busca de novo se venceu; se falhar, mantém o último dado bom."""
    if not vencido(cache, chave, tipo):
        return cache[chave]["dados"]
    try:
        dados = funcao()
        cache[chave] = {"quando": datetime.now().isoformat(), "dados": dados, "erro": None}
    except Exception as e:  # noqa
        log("Falha em %s: %s" % (nome, e))
        anterior = cache.get(chave, {})
        anterior["erro"] = str(e)[:200]
        anterior.setdefault("dados", None)
        anterior.setdefault("quando", datetime.now().isoformat())
        cache[chave] = anterior
    if cache[chave].get("erro"):
        avisos.append(nome)
    return cache[chave]["dados"]


# ---------------------------------------------------------------- agendas
def periodo(cfg):
    semanas = cfg.getint("geral", "semanas", fallback=3)
    seg = cfg.get("geral", "primeiro_dia", fallback="domingo").strip().lower().startswith("seg")
    hoje = date.today()
    recuo = hoje.weekday() if seg else (hoje.weekday() + 1) % 7
    inicio = hoje - timedelta(days=recuo)
    return inicio, inicio + timedelta(days=7 * semanas), seg


def eventos_ics(url, inicio, fim):
    import icalendar
    import recurring_ical_events
    cal = icalendar.Calendar.from_ical(baixar(url))
    saida = []
    for ev in recurring_ical_events.of(cal).between(inicio, fim):
        titulo = str(ev.get("SUMMARY", "")).strip() or "Ocupado"
        ini = ev.get("DTSTART").dt
        dtfim = ev.get("DTEND").dt if ev.get("DTEND") else None
        if isinstance(ini, datetime):
            if ini.tzinfo:
                ini = ini.astimezone().replace(tzinfo=None)   # converte para o fuso do PC
            saida.append({"dia": ini.date().isoformat(), "hora": ini.strftime("%H:%M"),
                          "titulo": titulo})
        else:  # dia inteiro (pode durar vários dias)
            ultimo = (dtfim - timedelta(days=1)) if isinstance(dtfim, date) and not isinstance(dtfim, datetime) else ini
            if ultimo < ini:
                ultimo = ini
            d = ini
            while d <= ultimo:
                saida.append({"dia": d.isoformat(), "hora": "", "titulo": titulo})
                d += timedelta(days=1)
    return saida


# ---------------------------------------------------------------- notícias
def manchetes(url, limite=10):
    raiz = ET.fromstring(baixar(url))
    titulos = []
    for el in raiz.iter():
        tag = el.tag.split("}")[-1]
        if tag in ("item", "entry"):
            for filho in el:
                if filho.tag.split("}")[-1] == "title" and filho.text:
                    titulos.append(" ".join(filho.text.split()))
                    break
        if len(titulos) >= limite:
            break
    return titulos


# ---------------------------------------------------------------- planilha
def _sem_acento(t):
    import unicodedata
    t = unicodedata.normalize("NFKD", str(t)).encode("ascii", "ignore").decode()
    return " ".join(t.lower().split())


def _parece_html(b):
    return b[:400].lower().lstrip().startswith((b"<!doctype", b"<html")) or b"<html" in b[:400].lower()


def baixar_bytes_planilha(url):
    """Baixa o arquivo da planilha (OneDrive, Google CSV ou arquivo local)."""
    import base64
    candidatos = []
    eh_onedrive = any(x in url for x in ("1drv.ms", "onedrive.live.com", "sharepoint.com"))
    if eh_onedrive:
        # 1) API pública de compartilhamento do OneDrive
        b64 = base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
        candidatos.append("https://api.onedrive.com/v1.0/shares/u!%s/root/content" % b64)
        # 2) o próprio link com download=1 (antes e depois do redirecionamento)
        candidatos.append(url + ("&" if "?" in url else "?") + "download=1")
        try:
            final = SESSAO.get(url, timeout=40, allow_redirects=True).url
            candidatos.append(final + ("&" if "?" in final else "?") + "download=1")
        except requests.RequestException:
            pass
    else:
        candidatos.append(url)

    conteudo = None
    for c in candidatos:
        try:
            b = baixar(c)
        except Exception:  # noqa
            continue
        if b[:2] == b"PK" or (not eh_onedrive and not _parece_html(b)):
            conteudo = b
            break
    if conteudo is None:
        raise RuntimeError("não consegui baixar a planilha (confira se o link está como "
                           "'Qualquer pessoa com o link pode ver')")
    return conteudo


def baixar_planilha(url):
    """Baixa uma planilha e devolve as linhas (lista de listas)."""
    conteudo = baixar_bytes_planilha(url)

    if conteudo[:2] == b"PK":  # Excel .xlsx
        import io
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(conteudo), data_only=True, read_only=True)
        aba = PLANILHA_ABA.get(url)
        ws = wb[aba] if aba and aba in wb.sheetnames else wb.worksheets[0]
        linhas = [list(l) for l in ws.iter_rows(values_only=True)]
    else:              # CSV
        import csv
        import io
        texto = conteudo.decode("utf-8-sig", errors="replace")
        linhas = [list(l) for l in csv.reader(io.StringIO(texto))]
    # tira linhas vazias e a "sobra" vazia à direita
    limpas = []
    for l in linhas:
        l = ["" if v is None else v for v in l]
        while l and str(l[-1]).strip() == "":
            l.pop()
        if any(str(v).strip() for v in l):
            limpas.append(l)
    return limpas


PLANILHA_ABA = {}   # url -> nome da aba (opcional, vem do painel.ini)


def _cabecalho(linhas):
    """Acha a linha de títulos: a primeira com 2+ textos nas 10 primeiras linhas."""
    for i, l in enumerate(linhas[:10]):
        textos = [v for v in l if isinstance(v, str) and v.strip()]
        if len(textos) >= 2:
            return i, [_sem_acento(v) for v in l]
    return 0, [_sem_acento(v) for v in (linhas[0] if linhas else [])]


def _achar_coluna(cab, nomes):
    for i, c in enumerate(cab):
        for n in nomes:
            if c == n or c.startswith(n):
                return i
    return None


def _texto(v):
    if isinstance(v, datetime):
        if v.hour == 0 and v.minute == 0:
            return v.strftime("%d/%m/%Y")
        return v.strftime("%d/%m/%Y %H:%M")
    if hasattr(v, "hour") and hasattr(v, "minute") and not isinstance(v, date):
        return "%02d:%02d" % (v.hour, v.minute)
    if isinstance(v, date):
        return v.strftime("%d/%m/%Y")
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return " ".join(str(v).split())


def _para_data(v):
    import re
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    m = re.search(r"(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?", str(v))
    if not m:
        m2 = re.search(r"(\d{4})-(\d{2})-(\d{2})", str(v))
        if m2:
            try:
                return date(int(m2.group(1)), int(m2.group(2)), int(m2.group(3)))
            except ValueError:
                return None
        return None
    dia, mes, ano = int(m.group(1)), int(m.group(2)), m.group(3)
    ano = (int(ano) + (2000 if len(ano) == 2 else 0)) if ano else date.today().year
    try:
        return date(ano, mes, dia)
    except ValueError:
        return None


def _para_hora(v):
    import re
    if v is None or v == "":
        return ""
    if hasattr(v, "hour") and hasattr(v, "minute"):
        return "%02d:%02d" % (v.hour, v.minute)
    if isinstance(v, float) and 0 <= v < 1:      # Excel guarda hora como fração do dia
        minutos = int(round(v * 24 * 60))
        return "%02d:%02d" % (minutos // 60, minutos % 60)
    m = re.search(r"(\d{1,2})\s*[:hH]\s*(\d{2})?", str(v))
    if m:
        return "%02d:%s" % (int(m.group(1)), m.group(2) or "00")
    return ""


DIAS_SEMANA = {"seg": 0, "ter": 1, "qua": 2, "qui": 3, "sex": 4, "sab": 5, "dom": 6}


def _dias_da_semana(v):
    """'segunda', 'seg e qua', 'seg a sex', 'todos os dias'... -> [0, 2]"""
    import re
    t = _sem_acento(v)
    if not t:
        return []
    if "todos" in t or "diario" in t or "todo dia" in t:
        return list(range(7))
    if "uteis" in t:
        return list(range(5))
    achados = [(m.start(), DIAS_SEMANA[m.group(1)])
               for m in re.finditer(r"\b(seg|ter|qua|qui|sex|sab|dom)", t)]
    dias = [d for _, d in sorted(achados)]
    if len(dias) == 2 and re.search(r"\b(a|ate)\b|-", t):   # intervalo: seg a sex
        a, b = dias
        return list(range(a, b + 1)) if a <= b else list(range(a, 7)) + list(range(0, b + 1))
    return sorted(set(dias))


COLS_DATA = ("data", "dia do mes", "quando")
COLS_SEMANA = ("dia da semana", "dias da semana", "dia", "dias", "semana")
COLS_HORA = ("hora", "horario", "inicio", "hr")
COLS_TITULO = ("atividade", "compromisso", "evento", "descricao", "o que", "tarefa",
               "assunto", "titulo", "recado", "item")
COLS_QUEM = ("quem", "pessoa", "responsavel", "membro", "nome", "filho", "para")
COLS_ATE = ("ate", "validade", "ate quando", "fim", "termino")


def agenda_da_planilha(url, inicio, fim):
    """Transforma a planilha em compromissos do calendário.
    Entende coluna de Data (dd/mm/aaaa) ou de Dia da semana (rotina semanal),
    Hora, Quem e Atividade."""
    linhas = baixar_planilha(url)
    i_cab, cab = _cabecalho(linhas)
    c_data = _achar_coluna(cab, COLS_DATA)
    c_sem = _achar_coluna(cab, COLS_SEMANA)
    c_hora = _achar_coluna(cab, COLS_HORA)
    c_tit = _achar_coluna(cab, COLS_TITULO)
    c_quem = _achar_coluna(cab, COLS_QUEM)
    usadas = {c for c in (c_data, c_sem, c_hora, c_tit, c_quem) if c is not None}

    def pega(l, c):
        return l[c] if c is not None and c < len(l) else ""

    saida = []
    for l in linhas[i_cab + 1:]:
        if c_tit is not None:
            titulo = _texto(pega(l, c_tit))
        else:
            titulo = " · ".join(_texto(v) for j, v in enumerate(l) if j not in usadas and _texto(v))
        quem = _texto(pega(l, c_quem))
        if quem and titulo:
            titulo = "%s: %s" % (quem, titulo)
        titulo = titulo or quem
        if not titulo:
            continue
        hora = _para_hora(pega(l, c_hora))

        d = _para_data(pega(l, c_data)) if c_data is not None else None
        if d is None and c_data is not None:
            # a coluna "data" às vezes traz o dia da semana
            dias = _dias_da_semana(pega(l, c_data))
        else:
            dias = []
        if d is None and not dias and c_sem is not None:
            d = _para_data(pega(l, c_sem))
            if d is None:
                dias = _dias_da_semana(pega(l, c_sem))

        if d is not None:
            saida.append({"dia": d.isoformat(), "hora": hora, "titulo": titulo[:120], "quem": quem})
        elif dias:
            x = inicio
            while x < fim:
                if x.weekday() in dias:
                    saida.append({"dia": x.isoformat(), "hora": hora, "titulo": titulo[:120], "quem": quem})
                x += timedelta(days=1)
    return saida


def ler_planilha(url, limite=12):
    """Recados: cada linha vira um item. Primeira linha = títulos.
    Se houver coluna "Até", o recado some depois dessa data."""
    linhas = baixar_planilha(url)
    if not linhas:
        return []
    i_cab, cab = _cabecalho(linhas)
    col_ate = _achar_coluna(cab, COLS_ATE)
    hoje = date.today()
    saida = []
    for l in linhas[i_cab + 1:]:
        if col_ate is not None and col_ate < len(l):
            d = _para_data(l[col_ate])
            if d and d < hoje:
                continue
        campos = [_texto(v) for i, v in enumerate(l) if _texto(v) and i != col_ate]
        if campos:
            saida.append(campos)
        if len(saida) >= limite:
            break
    return saida


def testar_planilha(url):
    """Mostra no Terminal o que o painel entendeu da planilha."""
    linhas = baixar_planilha(url)
    i_cab, cab = _cabecalho(linhas)
    print("Linhas lidas:", len(linhas))
    print("Títulos (linha %d):" % (i_cab + 1), linhas[i_cab] if linhas else "-")
    for nome, cols in (("Data", COLS_DATA), ("Dia da semana", COLS_SEMANA), ("Hora", COLS_HORA),
                       ("Atividade", COLS_TITULO), ("Quem", COLS_QUEM)):
        c = _achar_coluna(cab, cols)
        print("  %-14s -> %s" % (nome, ("coluna %d (%s)" % (c + 1, linhas[i_cab][c])) if c is not None else "não encontrada"))
    print("Primeiras linhas:")
    for l in linhas[i_cab + 1:i_cab + 6]:
        print("  ", [_texto(v) for v in l])
    hoje = date.today()
    ini = hoje - timedelta(days=hoje.weekday())
    evs = agenda_da_planilha(url, ini, ini + timedelta(days=21))
    print("Compromissos nas próximas 3 semanas:", len(evs))
    for e in sorted(evs, key=lambda e: (e["dia"], e["hora"]))[:15]:
        print("  ", e["dia"], e["hora"] or "--:--", e["titulo"])


# ---------------------------------------------------------------- planilha da família
def _num_valor(v):
    """'R$ 5.237,18' / 5237.18 -> 5237.18 (ou None)"""
    import re
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    m = re.search(r"-?\d{1,3}(?:\.\d{3})*(?:,\d+)?|-?\d+(?:,\d+)?", str(v or "").replace("R$", ""))
    if not m:
        return None
    try:
        return float(m.group(0).replace(".", "").replace(",", "."))
    except ValueError:
        return None


def _fmt_real(x):
    s = "%.2f" % x
    inteiro, dec = s.split(".")
    neg = inteiro.startswith("-")
    inteiro = inteiro.lstrip("-")
    grupos = []
    while inteiro:
        grupos.insert(0, inteiro[-3:])
        inteiro = inteiro[:-3]
    return "%sR$ %s,%s" % ("-" if neg else "", ".".join(grupos) or "0", dec)


def _separa_valor(texto):
    """'RENNER | R$ 654,14' -> ('RENNER', 'R$ 654,14')"""
    t = " ".join(str(texto).split())
    if "|" in t:
        a, b = t.split("|", 1)
        if "R$" in b or _num_valor(b) is not None:
            v = _num_valor(b)
            return a.strip(), (_fmt_real(v) if v is not None else b.strip())
    return t, ""


def _chave_cor(cell):
    try:
        f = cell.fill
        if f is None or f.fill_type in (None, "none"):
            return None
        c = f.fgColor
        if c is None:
            return None
        if c.type == "rgb" and c.rgb and str(c.rgb) not in ("00000000",):
            return ("rgb", str(c.rgb)[-6:].upper())
        if c.type == "theme":
            return ("theme", c.theme, round(float(c.tint or 0), 2))
        if c.type == "indexed":
            return ("idx", c.indexed)
    except Exception:  # noqa
        return None
    return None


def _aba(wb, nome):
    alvo = _sem_acento(nome)
    for n in wb.sheetnames:
        if _sem_acento(n) == alvo:
            return wb[n]
    for n in wb.sheetnames:
        if alvo in _sem_acento(n):
            return wb[n]
    raise RuntimeError("aba '%s' não encontrada (abas: %s)" % (nome, ", ".join(wb.sheetnames)))


def _ler_resumo(ws, mostrar_valores):
    """Aba RESUMO: tabelas com títulos Data | Dia | Hora | Item | Categoria | Valor | Origem.
    Lê todas as tabelas (Agenda de hoje, Próximos 7 dias...)."""
    eventos, data_ref = [], None
    cols = None
    for linha in ws.iter_rows(values_only=True):
        valores = list(linha)
        norm = [_sem_acento(v) if isinstance(v, str) else "" for v in valores]
        # data de referência ("Data  14/12/2026 Segunda-feira")
        if data_ref is None and norm and norm[0] == "data":
            for v in valores[1:]:
                d = _para_data(v) if v not in (None, "") else None
                if d:
                    data_ref = d
                    break
        # linha de títulos de uma tabela
        if "item" in norm and "data" in norm:
            cols = {}
            for i, n in enumerate(norm):
                for chave, nomes in (("data", ("data",)), ("hora", ("hora", "horario")),
                                     ("item", ("item", "descricao", "compromisso")),
                                     ("categoria", ("categoria", "tipo")),
                                     ("valor", ("valor",)), ("origem", ("origem",)),
                                     ("quem", ("quem", "pessoa", "responsavel"))):
                    if any(n == x or n.startswith(x + " ") or n.startswith(x + "(") for x in nomes) \
                            and chave not in cols:
                        cols[chave] = i
            continue
        if not cols:
            continue

        def pega(c):
            i = cols.get(c)
            return valores[i] if i is not None and i < len(valores) else None

        d = _para_data(pega("data")) if pega("data") not in (None, "") else None
        item = _texto(pega("item") or "")
        if not d or not item:
            continue
        valor = ""
        nv = _num_valor(pega("valor")) if pega("valor") not in (None, "") else None
        if nv is not None and mostrar_valores:
            valor = _fmt_real(nv)
        titulo, v2 = _separa_valor(item)
        eventos.append({"dia": d.isoformat(), "hora": _para_hora(pega("hora")),
                        "titulo": titulo, "valor": valor or (v2 if mostrar_valores else ""),
                        "categoria": _texto(pega("categoria") or ""),
                        "quem": _texto(pega("quem") or "")})
    return eventos, (data_ref.isoformat() if data_ref else None)


def _ler_planner(ws, mostrar_valores, categorias_conhecidas):
    """Aba PLANNER MENSAL: mês de referência, cabeçalho SEGUNDA..DOMINGO,
    linhas com os números dos dias e, abaixo de cada uma, os itens."""
    import calendar
    import re
    linhas = list(ws.iter_rows())
    # mês de referência
    ano = mes = None
    for row in linhas[:15]:
        for i, cell in enumerate(row):
            if isinstance(cell.value, str) and "mes de referencia" in _sem_acento(cell.value):
                for c2 in row[i + 1:]:
                    v = c2.value
                    if isinstance(v, (datetime, date)):
                        ano, mes = v.year, v.month
                    elif isinstance(v, str) and v.strip():
                        t = _sem_acento(v)
                        for k, nome in enumerate(MESES):
                            if _sem_acento(nome) in t:
                                mes = k + 1
                        m = re.search(r"(20\d\d)", t)
                        if m:
                            ano = int(m.group(1))
                    if ano and mes:
                        break
                break
        if ano and mes:
            break
    if not (ano and mes):
        hoje = date.today()
        ano, mes = hoje.year, hoje.month

    # cabeçalho dos dias da semana -> coluna de cada dia
    col_dia = {}
    nomes_sem = ["segunda", "terca", "quarta", "quinta", "sexta", "sabado", "domingo"]
    linha_cab = None
    for r, row in enumerate(linhas[:20]):
        achou = {}
        for cell in row:
            if isinstance(cell.value, str):
                t = _sem_acento(cell.value)
                for k, n in enumerate(nomes_sem):
                    if t.startswith(n):
                        achou[k] = cell.column - 1
        if len(achou) >= 5:
            col_dia, linha_cab = achou, r
            break
    if not col_dia:
        raise RuntimeError("não achei a linha SEGUNDA...DOMINGO na aba do planner")
    colunas = sorted(col_dia.values())

    # legenda de categorias pelas cores (linha acima do cabeçalho)
    legenda = {}
    for row in linhas[:linha_cab + 1]:
        for cell in row:
            if isinstance(cell.value, str) and cell.value.strip():
                k = _chave_cor(cell)
                nome = cell.value.strip()
                if k and _sem_acento(nome) in categorias_conhecidas:
                    legenda[k] = nome

    def numero(v):
        if isinstance(v, bool):
            return None
        if isinstance(v, (int, float)) and float(v).is_integer() and 1 <= int(v) <= 31:
            return int(v)
        if isinstance(v, str) and re.fullmatch(r"\s*\d{1,2}\s*", v) and 1 <= int(v) <= 31:
            return int(v)
        if isinstance(v, (datetime, date)):
            return v.day
        return None

    # linhas de números dos dias
    linhas_dias = []
    for r in range(linha_cab + 1, len(linhas)):
        row = linhas[r]
        nums = {}
        textos = 0
        for cell in row:
            c = cell.column - 1
            if c in colunas:
                n = numero(cell.value)
                if n is not None:
                    nums[c] = n
                elif isinstance(cell.value, str) and cell.value.strip():
                    textos += 1
        if len(nums) >= 2 and textos == 0:
            linhas_dias.append((r, nums))
    if not linhas_dias:
        raise RuntimeError("não achei as linhas com os números dos dias no planner")

    ultimo = calendar.monthrange(ano, mes)[1]
    esperado = 1
    dia_de = {}   # (linha_dias, coluna) -> data
    for r, nums in linhas_dias:
        for c in colunas:
            if nums.get(c) == esperado and esperado <= ultimo:
                dia_de[(r, c)] = date(ano, mes, esperado)
                esperado += 1

    passo = (linhas_dias[1][0] - linhas_dias[0][0]) if len(linhas_dias) > 1 else 10
    dias = {}
    for k, (r, nums) in enumerate(linhas_dias):
        fim_bloco = linhas_dias[k + 1][0] if k + 1 < len(linhas_dias) else min(len(linhas), r + passo)
        for rr in range(r + 1, fim_bloco):
            for cell in linhas[rr]:
                c = cell.column - 1
                d = dia_de.get((r, c))
                if d is None or not isinstance(cell.value, (str, int, float)):
                    continue
                texto = _texto(cell.value)
                if not texto or texto in ("0",):
                    continue
                titulo, valor = _separa_valor(texto)
                cat = legenda.get(_chave_cor(cell), "")
                dias.setdefault(d.isoformat(), []).append({
                    "dia": d.isoformat(), "hora": "", "titulo": titulo,
                    "valor": valor if mostrar_valores else "", "categoria": cat, "quem": ""})
    return {"ano": ano, "mes": mes, "dias": dias}


PERIODOS = [("manha", "Manhã", "☀️"), ("tarde", "Tarde", "🍴"), ("noite", "Noite", "🌙")]


def _ler_remedios(ws):
    """Aba MEDICAMENTOS: Criança | Período | Horário | Remédio | Dose | Médico |
    Próx. consulta | Até | Observação.  Linhas com "Até" vencido são ignoradas."""
    linhas = [list(l) for l in ws.iter_rows(values_only=True)]
    linhas = [l for l in linhas if any(v not in (None, "") for v in l)]
    if not linhas:
        return []
    i_cab, cab = _cabecalho(linhas)
    col = {
        "crianca": _achar_coluna(cab, ("crianca", "filho", "nome", "quem")),
        "periodo": _achar_coluna(cab, ("periodo", "turno")),
        "hora": _achar_coluna(cab, ("horario", "hora")),
        "remedio": _achar_coluna(cab, ("remedio", "medicamento", "medicacao")),
        "dose": _achar_coluna(cab, ("dose", "dosagem", "quantidade")),
        "medico": _achar_coluna(cab, ("medico", "medica", "doutor")),
        "consulta": _achar_coluna(cab, ("prox", "proxima consulta", "consulta", "retorno")),
        "ate": _achar_coluna(cab, ("ate", "fim", "termino", "validade")),
        "obs": _achar_coluna(cab, ("observacao", "obs", "observacoes")),
    }
    hoje = date.today()
    saida = []
    for l in linhas[i_cab + 1:]:
        def pega(k):
            c = col[k]
            return l[c] if c is not None and c < len(l) and l[c] is not None else ""
        crianca, remedio = _texto(pega("crianca")), _texto(pega("remedio"))
        if not crianca:
            continue
        ate = _para_data(pega("ate")) if pega("ate") != "" else None
        if ate and ate < hoje:
            continue
        hora = _para_hora(pega("hora"))
        per = _sem_acento(pega("periodo"))
        if per.startswith("man"):
            per = "manha"
        elif per.startswith(("tar", "alm")):
            per = "tarde"
        elif per.startswith(("noi", "jan", "dorm")):
            per = "noite"
        elif hora:
            h = int(hora[:2])
            per = "manha" if h < 12 else ("tarde" if h < 18 else "noite")
        else:
            per = "manha"
        consulta = _para_data(pega("consulta")) if pega("consulta") != "" else None
        saida.append({"crianca": crianca, "periodo": per, "hora": hora, "remedio": remedio,
                      "dose": _texto(pega("dose")), "medico": _texto(pega("medico")),
                      "consulta": consulta.isoformat() if consulta else "",
                      "ate": ate.isoformat() if ate else "", "obs": _texto(pega("obs"))})
    return saida


def ler_planilha_familia(url, aba_dia, aba_mes, mostrar_valores=True, aba_rem="MEDICAMENTOS"):
    import io
    import openpyxl
    conteudo = baixar_bytes_planilha(url)
    if conteudo[:2] != b"PK":
        raise RuntimeError("o link não trouxe um arquivo do Excel (.xlsx)")
    wb = openpyxl.load_workbook(io.BytesIO(conteudo), data_only=True)
    resumo, data_ref = _ler_resumo(_aba(wb, aba_dia), mostrar_valores)
    # categorias que aparecem no RESUMO ajudam a classificar o planner
    cats = {"financeiro", "compromisso", "pessoal", "educacao / estudo", "trabalho / reuniao",
            "administrativo / outro", "terapia", "saude"}
    cats |= {_sem_acento(e["categoria"]) for e in resumo if e["categoria"]}
    planner = _ler_planner(_aba(wb, aba_mes), mostrar_valores, cats)
    # item com o mesmo nome no RESUMO -> mesma categoria no planner
    cat_por_item = {_sem_acento(e["titulo"]): e["categoria"] for e in resumo if e["categoria"]}
    for lista in planner["dias"].values():
        for e in lista:
            if not e["categoria"]:
                e["categoria"] = cat_por_item.get(_sem_acento(e["titulo"]), "")
    try:
        remedios = _ler_remedios(_aba(wb, aba_rem))
    except RuntimeError:
        remedios = []          # aba ainda não criada
    return {"resumo": resumo, "data_resumo": data_ref, "planner": planner, "remedios": remedios}


def testar_familia(url, aba_dia, aba_mes):
    f = ler_planilha_familia(url, aba_dia, aba_mes, True)
    print("ABA '%s': data de referência = %s | itens lidos = %d" % (aba_dia, f["data_resumo"], len(f["resumo"])))
    for e in f["resumo"][:20]:
        print("   %s %-5s %-40s %-12s %s" % (e["dia"], e["hora"] or "", e["titulo"][:40], e["categoria"][:12], e["valor"]))
    p = f["planner"]
    total = sum(len(v) for v in p["dias"].values())
    print("ABA '%s': mês = %s/%d | dias com itens = %d | itens = %d" % (
        aba_mes, MESES[p["mes"] - 1], p["ano"], len(p["dias"]), total))
    for dia in sorted(p["dias"])[:8]:
        itens = p["dias"][dia]
        print("   %s: %s" % (dia, " ; ".join((e["titulo"] + (" (" + e["valor"] + ")" if e["valor"] else ""))[:45] for e in itens[:4])
                            + (" ..." if len(itens) > 4 else "")))


# ---------------------------------------------------------------- clima
def clima(lat, lon):
    r = SESSAO.get("https://api.open-meteo.com/v1/forecast", timeout=30, params={
        "latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": 4,
        "current": "temperature_2m,weather_code",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
    })
    r.raise_for_status()
    j = r.json()
    dias = []
    for i, d in enumerate(j["daily"]["time"]):
        dias.append({"dia": d, "cod": j["daily"]["weather_code"][i],
                     "max": round(j["daily"]["temperature_2m_max"][i]),
                     "min": round(j["daily"]["temperature_2m_min"][i]),
                     "chuva": (j["daily"].get("precipitation_probability_max") or [None] * 9)[i]})
    return {"temp": round(j["current"]["temperature_2m"]),
            "cod": j["current"]["weather_code"], "dias": dias}


# ---------------------------------------------------------------- colégio
def agenda_escola(cfg):
    """Entra no portal com login e senha e lê a agenda.
    Funciona com portais de formulário comum. Portais com captcha,
    código por SMS ou montados só em JavaScript não funcionam."""
    import re
    from bs4 import BeautifulSoup
    from urllib.parse import urljoin

    e = cfg["escola"]
    s = SESSAO
    pag = s.get(e["url_login"], timeout=40)
    sopa = BeautifulSoup(pag.text, "html.parser")
    form = sopa.find("form")
    if form is None:
        raise RuntimeError("formulário de login não encontrado")
    dados = {i.get("name"): i.get("value", "") for i in form.find_all("input") if i.get("name")}
    dados[e["campo_usuario"]] = e["usuario"]
    dados[e["campo_senha"]] = e["senha"]
    destino = urljoin(e["url_login"], form.get("action") or e["url_login"])
    s.post(destino, data=dados, timeout=40).raise_for_status()

    pag = s.get(e["url_agenda"], timeout=40)
    pag.raise_for_status()
    sopa = BeautifulSoup(pag.text, "html.parser")
    itens = sopa.select(e["seletor_item"])
    if not itens:
        with open(os.path.join(PASTA, "escola_debug.html"), "w", encoding="utf-8") as f:
            f.write(pag.text)
        raise RuntimeError("nenhum item na agenda (página salva em escola_debug.html)")

    re_data = re.compile(r"(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?")
    hoje = date.today()
    saida = []
    for it in itens:
        el_d = it.select_one(e.get("seletor_data", "")) if e.get("seletor_data") else None
        el_t = it.select_one(e.get("seletor_titulo", "")) if e.get("seletor_titulo") else None
        m = re_data.search((el_d or it).get_text(" "))
        if not m:
            continue
        dia, mes, ano = int(m.group(1)), int(m.group(2)), m.group(3)
        ano = int(ano) + (2000 if ano and len(ano) == 2 else 0) if ano else hoje.year
        try:
            d = date(ano, mes, dia)
        except ValueError:
            continue
        if not m.group(3) and d < hoje - timedelta(days=60):
            d = date(ano + 1, mes, dia)
        titulo = " ".join((el_t or it).get_text(" ").split())[:120]
        saida.append({"dia": d.isoformat(), "hora": "", "titulo": titulo})
    return saida


# ---------------------------------------------------------------- cores
PALAVRAS_FIN_PADRAO = ("pagar, pagamento, boleto, conta, fatura, imposto, iptu, ipva, irpf, "
                       "banco, cartao, vencimento, vence, financeiro, parcela, prestacao, aluguel, "
                       "condominio, mensalidade, salario, transferencia, pix, dívida, divida, "
                       "emprestimo, financiamento, seguro, investimento, energia, luz, agua, gas, "
                       "internet, telefone, darf, issqn, iss, pis, cofins, confis, inss, fgts, "
                       "irrf, anuidade, apuracao, tributo, taxa")


def ler_cores(cfg):
    """[cores]  Nome[, apelido...] = #cor   e   Financeiro = #cor"""
    pessoas, cor_fin, palavras = [], None, PALAVRAS_FIN_PADRAO
    if cfg.has_section("cores"):
        for chave, valor in cfg.items("cores"):
            k = _sem_acento(chave)
            if k == "palavras_financeiro":
                palavras = valor
            elif k == "financeiro":
                cor_fin = valor.strip()
            else:
                nomes = [n.strip() for n in chave.split(",") if n.strip()]
                pessoas.append((nomes[0], nomes, valor.strip()))
    fin = [_sem_acento(p) for p in palavras.split(",") if p.strip()]
    return {"pessoas": pessoas, "fin_cor": cor_fin, "fin_palavras": fin}


def _tem_nome(texto, nome):
    import re
    return re.search(r"(?<!\w)" + re.escape(nome) + r"(?!\w)", texto or "", re.I) is not None


def cor_do_evento(ev, ag, cores):
    import re
    titulo = ev.get("titulo", "")
    # 1) financeiro vence tudo
    if cores["fin_cor"]:
        if (_sem_acento(ev.get("categoria", "")).startswith("financ") or "R$" in titulo
                or (ev.get("valor") or "").strip()):
            return cores["fin_cor"]
        t = _sem_acento(titulo)
        for p in cores["fin_palavras"]:
            if re.search(r"(?<!\w)" + re.escape(p) + r"s?(?!\w)", t):
                return cores["fin_cor"]
    # 2) coluna "Quem" da planilha  3) dono da agenda  4) nome no título
    for texto in (ev.get("quem", ""), ag["nome"], titulo, ev.get("categoria", "")):
        for _, nomes, cor in cores["pessoas"]:
            if any(_tem_nome(texto, n) for n in nomes):
                return cor
    return ag["cor"]


# ---------------------------------------------------------------- página
def _bloco_clima(cfg, tempo, esc):
    if not tempo:
        return ""
    ic, desc = CLIMA.get(tempo["cod"], ("🌡️", ""))
    prev = ""
    for dd in tempo["dias"][1:4]:
        dt = date.fromisoformat(dd["dia"])
        ic2 = CLIMA.get(dd["cod"], ("🌡️", ""))[0]
        chuva = ' <small>%s%%</small>' % dd["chuva"] if dd.get("chuva") is not None else ""
        prev += '<div class="pv"><span>%s</span><em>%s</em>%d° / %d°%s</div>' % (
            DIAS_CURTOS[dt.weekday()], ic2, dd["max"], dd["min"], chuva)
    return ('<div class="agora"><span class="ic">%s</span><span class="t">%d°</span>'
            '<span class="d">%s<br>%s</span></div><div class="prev">%s</div>') % (
        ic, tempo["temp"], esc(cfg.get("geral", "cidade", fallback="")), esc(desc), prev)


def _ordena(evs):
    return sorted(evs, key=lambda e: (e.get("hora", "") != "", e.get("hora", "")))


def _cor(ev, cores, cor_padrao):
    return cor_do_evento(ev, {"nome": ev.get("_agenda", ""), "cor": ev.get("_cor", cor_padrao)}, cores)


def _foto(nome, cor, esc, classe="foto"):
    """Procura fotos/<nome>.jpg|jpeg|png na pasta do painel; senão, um círculo com a inicial."""
    base = _sem_acento(nome).replace(" ", "-")
    try:
        arquivos = os.listdir(os.path.join(PASTA, "fotos"))
    except OSError:
        arquivos = []
    for arq in sorted(arquivos):
        raiz, ext = os.path.splitext(arq)
        if ext.lower() in (".jpg", ".jpeg", ".png") and _sem_acento(raiz).replace(" ", "-") == base:
            return '<img class="%s" style="border-color:%s" src="fotos/%s">' % (classe, esc(cor), esc(arq))
    return '<div class="%s ini" style="border-color:%s;background:%s">%s</div>' % (
        classe, esc(cor), esc(cor), esc(nome[:1].upper()))


def _grupos_remedios(ctx, padrao):
    """[(nome_pessoa, cor, nome_na_planilha, [remédios])] na ordem das pessoas do painel."""
    pessoas = [(n, nomes, c) for n, nomes, c in ctx["cores"]["pessoas"]]
    grupos = {}
    for r in ctx.get("remedios") or []:
        chave, cor = r["crianca"], padrao
        for n, nomes, c in pessoas:
            if any(_tem_nome(r["crianca"], x) for x in nomes):
                chave, cor = n, c
                break
        g = grupos.setdefault(chave, {"cor": cor, "nome": r["crianca"], "itens": []})
        g["itens"].append(r)
    ordem = [n for n, _, _ in pessoas if n in grupos] + [k for k in grupos if k not in [p[0] for p in pessoas]]
    return [(k, grupos[k]["cor"], grupos[k]["nome"], grupos[k]["itens"]) for k in ordem]


def montar_html(cfg, ctx):
    esc = html.escape
    hoje = date.today()
    cores = ctx["cores"]
    padrao = ctx["cor_familia"]
    usadas = set()

    def item_html(ev, classe):
        cor = _cor(ev, cores, padrao)
        usadas.add(cor)
        fundo = cor + "22" if len(cor) == 7 and cor.startswith("#") else "transparent"
        partes = []
        if ev.get("hora"):
            partes.append('<span class="h">%s</span>' % esc(ev["hora"]))
        partes.append('<span class="t">%s</span>' % esc(ev["titulo"]))
        if classe == "it" and ev.get("categoria"):
            partes.append('<span class="c">%s</span>' % esc(ev["categoria"]))
        if ev.get("valor"):
            partes.append('<span class="v">%s</span>' % esc(ev["valor"]))
        return '<div class="%s" style="border-color:%s;background:%s">%s</div>' % (
            classe, esc(cor), esc(fundo), "".join(partes))

    # ---------- tela do DIA
    evs_hoje = _ordena(ctx["dias"].get(hoje.isoformat(), []))
    if evs_hoje:
        lista_hoje = "".join(item_html(e, "it") for e in evs_hoje)
    else:
        lista_hoje = '<div class="vazio">Nada marcado para hoje 🙂</div>'
    total = sum(_num_valor(e["valor"]) or 0 for e in evs_hoje
                if e.get("valor") and _cor(e, cores, padrao) == cores.get("fin_cor"))
    rod_hoje = ('<div class="total">Financeiro do dia: <b>%s</b></div>' % _fmt_real(total)) if total else ""
    titulo_hoje = "Hoje · %s, %d de %s" % (DIAS[hoje.weekday()].lower(), hoje.day, MESES[hoje.month - 1])

    prox = []
    for k in range(1, 8):
        d = hoje + timedelta(days=k)
        evs = _ordena(ctx["dias"].get(d.isoformat(), []))
        if not evs:
            continue
        prox.append('<div class="pd"><div class="pdt">%s %02d/%02d</div>%s</div>' % (
            DIAS_CURTOS[d.weekday()].capitalize(), d.day, d.month,
            "".join(item_html(e, "mi") for e in evs)))
    bloco_prox = "".join(prox) or '<div class="vazio">Sem compromissos nos próximos dias</div>'

    bloco_recados = ""
    if ctx.get("recados") is not None:
        itens = "".join('<li><b>%s</b>%s</li>' % (
            esc(r[0]), (" — " + esc(" · ".join(r[1:]))) if len(r) > 1 else "") for r in ctx["recados"])
        bloco_recados = '<div class="rec"><h3>%s</h3><ul>%s</ul></div>' % (
            esc(cfg.get("planilha", "titulo", fallback="Recados")), itens or '<li class="vazio">Nenhum recado</li>')

    classe_lista = "lista" + (" muitos" if len(evs_hoje) > 7 else "") + (" muitissimos" if len(evs_hoje) > 11 else "")
    tela_dia = ('<section class="tela" id="t-dia"><div class="col1"><h2>%s</h2><div class="' + classe_lista + '">%s</div>%s</div>'
                '<div class="col2"><h2>Próximos dias</h2><div class="lista2">%s</div>%s</div></section>') % (
        esc(titulo_hoje), lista_hoje, rod_hoje, bloco_prox, bloco_recados)

    # ---------- tela do MÊS
    import calendar
    ano, mes = ctx["mes_ano"], ctx["mes_mes"]
    semanas = calendar.Calendar(firstweekday=0).monthdatescalendar(ano, mes)
    cabe = 4 if len(semanas) <= 5 else 3          # quantas linhas cabem em cada dia
    max_lin = min(cfg.getint("geral", "eventos_por_dia", fallback=cabe), cabe)
    cab = "".join('<div class="cab">%s</div>' % DIAS[i] for i in range(7))
    cel = []
    for semana in semanas:
        for d in semana:
            if d.month != mes:
                cel.append('<div class="dm fora"></div>')
                continue
            evs = _ordena(ctx["mes_dias"].get(d.isoformat(), []))
            linhas = "".join(item_html(e, "mi") for e in evs[:max_lin])
            mais = ('<span class="mais">+%d</span>' % (len(evs) - max_lin)) if len(evs) > max_lin else ""
            classe = "dm hoje" if d == hoje else ("dm passado" if d < hoje else "dm")
            cel.append('<div class="%s"><div class="num">%d%s</div>%s</div>' % (classe, d.day, mais, linhas))
    tela_mes = ('<section class="tela" id="t-mes"><h2 class="tmes">%s de %d</h2>'
                '<div class="grade" style="grid-template-rows:auto repeat(%d,1fr)">%s%s</div></section>') % (
        MESES[mes - 1].capitalize(), ano, len(semanas), cab, "".join(cel))

    # ---------- tela POR INTEGRANTE (hoje)
    pessoas = [(nome, cor) for nome, _, cor in cores["pessoas"]]
    cor_para_pessoa = {cor: nome for nome, cor in pessoas}
    colunas = {nome: [] for nome, _ in pessoas}
    colunas["Família"], colunas["Contas"] = [], []
    for e in evs_hoje:
        cor = _cor(e, cores, padrao)
        if cores.get("fin_cor") and cor == cores["fin_cor"]:
            colunas["Contas"].append(e)
        else:
            colunas[cor_para_pessoa.get(cor, "Família")].append(e)
    ordem = [(n, c) for n, c in pessoas] + [("Família", padrao)]
    if colunas["Contas"]:
        ordem.append(("Contas", cores.get("fin_cor") or "#D62828"))
    cols_html = []
    for nome, cor in ordem:
        evs = colunas.get(nome, [])
        if nome == "Contas":
            topo = '<div class="foto ini" style="border-color:%s;background:%s">R$</div>' % (esc(cor), esc(cor))
        elif nome == "Família":
            topo = '<div class="foto ini" style="border-color:%s;background:%s">♥</div>' % (esc(cor), esc(cor))
        else:
            topo = _foto(nome, cor, esc)
        corpo = "".join(item_html(e, "pi") for e in evs) or '<div class="livre">Livre ✨</div>'
        tot = ""
        if nome == "Contas":
            soma = sum(_num_valor(e.get("valor")) or 0 for e in evs)
            if soma:
                tot = '<div class="ptot">%s</div>' % _fmt_real(soma)
        cols_html.append('<div class="pcol" style="border-top-color:%s">%s<div class="pnome">%s</div>'
                         '<div class="pitens">%s</div>%s</div>' % (esc(cor), topo, esc(nome), corpo, tot))
    tela_pessoas = ('<section class="tela" id="t-pessoas"><h2>Hoje, por integrante</h2>'
                    '<div class="pgrade">%s</div></section>') % "".join(cols_html)

    # ---------- telas do COLÉGIO (uma por filho)
    telas_escola = []
    for k, esc_dados in enumerate(ctx.get("escolas", [])):
        nome = esc_dados["nome"]
        cor = dict(pessoas).get(nome, padrao)
        itens = esc_dados.get("itens") or []
        hoje_iso = hoje.isoformat()
        aulas = [i for i in itens if i["dia"] == hoje_iso and i.get("tipo", "").lower().startswith("aula normal")]
        fora = [i for i in itens if not i.get("tipo", "").lower().startswith("aula normal") and i["dia"] >= hoje_iso]
        lista_aulas = "".join(
            '<div class="aula" style="border-color:%s;background:%s22"><b>%s%s</b>%s</div>' % (
                esc(cor), esc(cor), esc(a.get("hora", "")), esc(("–" + a["fim"]) if a.get("fim") else ""),
                esc(a["titulo"])) for a in sorted(aulas, key=lambda a: a.get("hora", "")))
        if not lista_aulas:
            lista_aulas = '<div class="livre">%s</div>' % ("Sem aulas hoje" if itens else "Aguardando ligação com o portal do colégio")
        eventos = []
        for i in sorted(fora, key=lambda i: (i["dia"], i.get("hora", "")))[:14]:
            d = date.fromisoformat(i["dia"])
            eventos.append('<div class="eesc"><span class="ed">%s %02d/%02d</span><span class="et">%s</span>'
                           '<span class="tp">%s</span></div>' % (
                               DIAS_CURTOS[d.weekday()].capitalize(), d.day, d.month,
                               esc((i.get("hora", "") + " " if i.get("hora") else "") + i["titulo"]),
                               esc(i.get("tipo", ""))))
        bloco_ev = "".join(eventos) or '<div class="livre">Nada fora da rotina nos próximos dias</div>'
        telas_escola.append(
            ('<section class="tela" id="t-esc%d"><div class="ecab" style="border-color:%s">%s'
             '<div><div class="enome">%s</div><div class="eturma">%s</div></div></div>'
             '<div class="ecorpo"><div class="ecol"><h2>Aulas de hoje</h2>%s</div>'
             '<div class="ecol"><h2>Próximos eventos do colégio</h2>%s</div></div></section>') % (
                k, esc(cor), _foto(nome, cor, esc, "foto grande"), esc("Colégio · " + esc_dados.get("nome_completo", nome)),
                esc(esc_dados.get("turma", "")), lista_aulas, bloco_ev))

    # ---------- telas de REMÉDIOS (uma por criança)
    telas_rem, rot_rem = [], []
    for k, (nome, cor, nome_plan, itens) in enumerate(_grupos_remedios(ctx, padrao)):
        medico = next((i["medico"] for i in itens if i["medico"]), "")
        consulta = next((i["consulta"] for i in itens if i["consulta"]), "")
        chips = ""
        if medico:
            chips += '<span class="rchip">👩‍⚕️ %s</span>' % esc(medico)
        if consulta:
            dc = date.fromisoformat(consulta)
            chips += '<span class="rchip">📅 Próxima consulta: %02d/%02d/%d</span>' % (dc.day, dc.month, dc.year)
        blocos = []
        for chave, rotulo, icone in PERIODOS:
            doses = sorted([i for i in itens if i["periodo"] == chave], key=lambda i: i["hora"] or "99")
            linhas = "".join(
                '<div class="rit"><b>%s</b><span class="rn">%s</span><span class="rd">%s</span></div>' % (
                    esc(i["hora"] or ""), esc(i["remedio"]), esc(i["dose"])) for i in doses
            ) or '<div class="livre">Nada neste período</div>'
            blocos.append('<div class="rper"><div class="rcab" style="background:%s"><span>%s</span>%s</div>'
                          '<div class="rcorpo">%s</div></div>' % (esc(cor), icone, esc(rotulo), linhas))
        obs = []
        for i in itens:
            if i["obs"]:
                obs.append("%s: %s" % (i["remedio"], i["obs"]) if i["remedio"] else i["obs"])
            if i["ate"]:
                da = date.fromisoformat(i["ate"])
                obs.append("%s até %02d/%02d" % (i["remedio"], da.day, da.month))
        bloco_obs = ('<div class="robs"><b>📝 Observações</b> %s</div>' % esc(" · ".join(obs))) if obs else ""
        telas_rem.append(
            ('<section class="tela" id="t-rem%d"><div class="ecab" style="border-color:%s">%s'
             '<div><div class="enome">Remédios · %s</div><div class="rchips">%s</div></div></div>'
             '<div class="rgrade">%s</div>%s</section>') % (
                k, esc(cor), _foto(nome, cor, esc, "foto grande"), esc(nome_plan), chips,
                "".join(blocos), bloco_obs))
        rot_rem.append("Remédios " + nome)

    # ---------- legenda e rodapé
    itens_leg = [(nome, cor) for nome, _, cor in cores["pessoas"]]
    if cores["fin_cor"]:
        itens_leg.append(("Financeiro", cores["fin_cor"]))
    if padrao in usadas and padrao not in [c for _, c in itens_leg]:
        itens_leg.append(("Família", padrao))
    legenda = "".join('<span><i style="background:%s"></i>%s</span>' % (esc(c), esc(n)) for n, c in itens_leg)
    aviso = ('<div class="aviso">⚠ %s</div>' % esc(" · ".join(ctx["avisos"]))) if ctx["avisos"] else ""

    ids = (["t-dia", "t-pessoas", "t-mes"] + ["t-esc%d" % k for k in range(len(telas_escola))]
           + ["t-rem%d" % k for k in range(len(telas_rem))])
    rotulos = ["Hoje", "Integrantes", "Mês"] + [e["nome"] for e in ctx.get("escolas", [])] + rot_rem
    manchetes_js = json.dumps(ctx["noticias"], ensure_ascii=False).replace("</", "<\\/")
    return PAGINA % {
        "clima": _bloco_clima(cfg, ctx["tempo"], esc), "dia": tela_dia, "mes": tela_mes,
        "legenda": legenda, "aviso": aviso, "manchetes": manchetes_js,
        "atualizado": datetime.now().strftime("%H:%M"),
        "troca": max(5, cfg.getint("planilha_familia", "troca_segundos", fallback=20)),
        "telas": tela_dia + tela_pessoas + tela_mes + "".join(telas_escola) + "".join(telas_rem),
        "ids": json.dumps(ids),
        "pontos": "".join('<span id="p%d">%s</span>' % (k, esc(n)) for k, n in enumerate(rotulos)),
    }


PAGINA = """<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="utf-8">
<title>Painel da Família</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
html,body{height:100%%;background:#f4f6f8;color:#1d2733;font-family:"Segoe UI",-apple-system,Arial,sans-serif;overflow:hidden;cursor:none}
body{display:flex;flex-direction:column;padding:1.2vh 1.4vw;gap:1.1vh}
.topo{display:flex;justify-content:space-between;align-items:center}
#hora{font-size:8.5vh;font-weight:300;line-height:1}
#data{font-size:2.8vh;color:#5f6c7b;margin-top:.4vh}
.clima{display:flex;gap:2vw;align-items:center}
.agora{display:flex;align-items:center;gap:.8vw}
.agora .ic{font-size:6vh}.agora .t{font-size:7vh;font-weight:300}
.agora .d{font-size:2.1vh;color:#5f6c7b}
.prev{display:flex;gap:1.2vw}
.pv{text-align:center;font-size:2vh;color:#33414f}
.pv span{display:block;color:#5f6c7b;text-transform:capitalize}
.pv em{display:block;font-style:normal;font-size:3.4vh;line-height:1.2}
.pv small{color:#2f7bc0}
.noticia{background:#fff;border:1px solid #e1e6eb;border-radius:1vh;padding:1vh 1.2vw;font-size:2.5vh;
 white-space:nowrap;overflow:hidden;text-overflow:ellipsis;transition:opacity .6s}
.noticia b{color:#c0392b;margin-right:.6vw}
.palco{flex:1;position:relative;min-height:0}
.tela{position:absolute;top:0;left:0;right:0;bottom:0;opacity:0;transition:opacity .8s;display:flex;gap:1vw}
.tela.ativa{opacity:1}
h2{font-size:3vh;font-weight:600;margin-bottom:1vh;color:#1d2733}
/* dia */
#t-dia .col1{flex:1.45;background:#fff;border:1px solid #e1e6eb;border-radius:1vh;padding:1.6vh 1.4vw;display:flex;flex-direction:column;min-height:0}
#t-dia .col2{flex:1;background:#fff;border:1px solid #e1e6eb;border-radius:1vh;padding:1.6vh 1.2vw;overflow:hidden;min-height:0}
.lista{flex:1;overflow:hidden}
.muitos .it{font-size:2.1vh;padding:.5vh .8vw;margin-bottom:.5vh}
.muitissimos .it{font-size:1.75vh;padding:.3vh .7vw;margin-bottom:.35vh}
.it{display:flex;align-items:center;gap:1vw;font-size:2.7vh;border-left:.9vh solid;border-radius:.5vh;padding:.9vh 1vw;margin-bottom:.8vh}
.it .h{font-weight:700;min-width:5.5vw}
.it .t{flex:1;font-weight:500}
.it .c{font-size:1.9vh;color:#5f6c7b;background:#fff;border-radius:2vh;padding:.2vh .8vw}
.it .v{font-weight:700;white-space:nowrap}
.total{margin-top:auto;padding-top:1vh;border-top:1px solid #eef1f4;font-size:2.4vh;color:#33414f;text-align:right}
.total b{color:#D62828}
.pd{margin-bottom:1.1vh}
.pdt{font-size:2vh;font-weight:700;color:#5f6c7b;margin-bottom:.4vh}
.mi{display:flex;gap:.5vw;font-size:1.75vh;border-left:.6vh solid;border-radius:.3vh;padding:.2vh .5vw;margin-bottom:.3vh;white-space:nowrap;overflow:hidden}
.mi .h{font-weight:700}
.mi .t{overflow:hidden;text-overflow:ellipsis;flex:1}
.mi .v{font-weight:600;color:#33414f}
.vazio{font-size:2.4vh;color:#8a96a3;padding:1vh 0}
.rec{margin-top:1.4vh;border-top:1px solid #eef1f4;padding-top:1vh}
.rec h3{font-size:2.2vh;color:#c0392b;margin-bottom:.6vh}
.rec ul{list-style:none}.rec li{font-size:1.9vh;padding:.4vh 0}
/* mês */
#t-mes{flex-direction:column;gap:.6vh}
.tmes{margin-bottom:0}
.grade{flex:1;display:grid;grid-template-columns:repeat(7,1fr);gap:.5vh .4vw;min-height:0}
.cab{text-align:center;font-size:1.9vh;color:#5f6c7b;text-transform:uppercase;letter-spacing:.1em}
.dm{background:#fff;border:1px solid #e1e6eb;border-radius:.8vh;padding:.5vh .4vw;overflow:hidden;min-height:0}
.dm.fora{background:transparent;border:none}
.dm.passado{opacity:.5}
.dm.hoje{background:#fff8e6;box-shadow:inset 0 0 0 2px #e6a817}
.num{font-size:2vh;font-weight:700;color:#33414f;margin-bottom:.3vh}
.hoje .num{color:#b7790a}
.dm .mi{font-size:1.5vh}
.mais{float:right;font-size:1.5vh;font-weight:600;color:#fff;background:#5f6c7b;border-radius:1vh;padding:0 .5vw}
/* por integrante */
#t-pessoas{flex-direction:column}
.pgrade{flex:1;display:flex;gap:.8vw;min-height:0}
.pcol{flex:1;background:#fff;border:1px solid #e1e6eb;border-top:.8vh solid;border-radius:1vh;padding:1.4vh .7vw;
 display:flex;flex-direction:column;align-items:center;min-width:0;overflow:hidden}
.foto{width:11vh;height:11vh;border-radius:50%%;object-fit:cover;border:.5vh solid;flex:none}
.foto.ini{display:flex;align-items:center;justify-content:center;color:#fff;font-size:4.5vh;font-weight:700}
.foto.grande{width:16vh;height:16vh;font-size:7vh}
.pnome{font-size:2.6vh;font-weight:700;margin:.8vh 0 1vh}
.pitens{width:100%%;overflow:hidden}
.pi{display:flex;flex-direction:column;font-size:1.9vh;border-left:.7vh solid;border-radius:.4vh;padding:.5vh .5vw;margin-bottom:.6vh}
.pi .h{font-weight:700}.pi .v{font-weight:700}
.livre{font-size:2vh;color:#8a96a3;text-align:center;padding:1vh 0}
.ptot{margin-top:auto;font-size:2.2vh;font-weight:700;color:#D62828}
/* colégio */
section[id^="t-esc"]{flex-direction:column}
.ecab{display:flex;align-items:center;gap:1.5vw;background:#fff;border:1px solid #e1e6eb;border-left:1vh solid;border-radius:1vh;padding:1.2vh 1.4vw}
.enome{font-size:3.6vh;font-weight:700}.eturma{font-size:2.2vh;color:#5f6c7b}
.ecorpo{flex:1;display:flex;gap:1vw;min-height:0}
.ecol{flex:1;background:#fff;border:1px solid #e1e6eb;border-radius:1vh;padding:1.4vh 1.2vw;overflow:hidden}
.aula{display:flex;gap:1vw;font-size:2.3vh;border-left:.8vh solid;border-radius:.4vh;padding:.7vh .8vw;margin-bottom:.6vh}
.aula b{min-width:9vw}
.eesc{display:flex;gap:.8vw;align-items:center;font-size:2vh;padding:.7vh 0;border-bottom:1px solid #eef1f4}
.eesc .ed{font-weight:700;min-width:7vw;color:#33414f}.eesc .et{flex:1}
.eesc .tp{font-size:1.6vh;color:#5f6c7b;background:#f1f4f7;border-radius:2vh;padding:.2vh .7vw}
/* navegadores antigos (iPad com iOS 12) não têm "gap" em flex: usa margens */
.semgap .tela>*+*,.semgap .pgrade>*+*,.semgap .ecorpo>*+*{margin-left:1vw}
.semgap #t-mes>*+*,.semgap #t-pessoas>*+*,.semgap section[id^="t-esc"]>*+*{margin-left:0;margin-top:.8vh}
.semgap .it>*+*,.semgap .mi>*+*,.semgap .aula>*+*,.semgap .eesc>*+*,.semgap .agora>*+*,
.semgap .prev>*+*,.semgap .clima>*+*,.semgap .ecab>*+*{margin-left:.8vw}
.semgap body>*+*{margin-top:1vh}
/* remédios */
section[id^="t-rem"]{flex-direction:column}
.rchips{margin-top:.6vh}.rchip{display:inline-block;font-size:2vh;background:#f1f4f7;border-radius:2vh;padding:.3vh 1vw;margin-right:.6vw}
.rgrade{flex:1;display:flex;gap:1vw;min-height:0}
.semgap .rgrade>*+*{margin-left:1vw}
.rper{flex:1;background:#fff;border:1px solid #e1e6eb;border-radius:1vh;overflow:hidden;display:flex;flex-direction:column}
.rcab{color:#fff;font-size:3vh;font-weight:700;padding:1.2vh 1.2vw}
.rcab span{margin-right:.8vw}
.rcorpo{padding:1.2vh 1.2vw;overflow:hidden}
.rit{display:flex;align-items:baseline;font-size:2.6vh;padding:1vh 0;border-bottom:1px solid #eef1f4}
.rit b{min-width:7vw}.rit .rn{flex:1;font-weight:600}.rit .rd{color:#33414f;margin-left:1vw}
.robs{background:#fff;border:1px solid #e1e6eb;border-radius:1vh;padding:1.2vh 1.2vw;font-size:2.1vh}
/* álbum de fotos (tela cheia) */
#t-foto{position:fixed;top:0;left:0;right:0;bottom:0;background:#000;z-index:50;opacity:0;visibility:hidden;transition:opacity 1s,visibility 1s}
#t-foto.on{opacity:1;visibility:visible}
#t-foto img{position:absolute;top:0;left:0;width:100%%;height:100%%;object-fit:contain;opacity:0;transition:opacity 1s}
#t-foto img.on{opacity:1}
/* rodapé */
.rodape{display:flex;justify-content:space-between;align-items:center;font-size:1.8vh;color:#5f6c7b;gap:1vw}
.rodape .leg span{margin-right:1.1vw}
.rodape i{display:inline-block;width:1.4vh;height:1.4vh;border-radius:50%%;margin-right:.4vw;vertical-align:-.1vh}
.pontos span{display:inline-block;margin-left:.6vw;padding:.2vh .7vw;border-radius:2vh;background:#e8ecf0}
.pontos span.on{background:#1d2733;color:#fff}
.aviso{color:#b86e00}
</style></head><body>
<div class="topo">
 <div><div id="hora">--:--</div><div id="data"></div></div>
 <div class="clima">%(clima)s</div>
</div>
<div class="noticia" id="noticia"></div>
<div class="palco">%(telas)s</div>
<div id="t-foto"><img id="foto-a" alt=""><img id="foto-b" alt=""></div>
<div class="rodape"><div class="leg">%(legenda)s</div>%(aviso)s
 <div><span id="off" style="display:none;color:#b86e00">⚠ sem conexão com o computador · </span><span class="pontos">%(pontos)s</span> · atualizado às %(atualizado)s</div></div>
<script>
(function(){var f=document.createElement("div");f.style.display="flex";f.style.flexDirection="column";f.style.rowGap="1px";
 f.appendChild(document.createElement("div"));f.appendChild(document.createElement("div"));document.body.appendChild(f);
 if(f.scrollHeight!==1){document.documentElement.className+=" semgap";}f.parentNode.removeChild(f);})();
var DIAS=["Domingo","Segunda-feira","Terça-feira","Quarta-feira","Quinta-feira","Sexta-feira","Sábado"];
var MESES=["janeiro","fevereiro","março","abril","maio","junho","julho","agosto","setembro","outubro","novembro","dezembro"];
function relogio(){var d=new Date();
 document.getElementById("hora").textContent=("0"+d.getHours()).slice(-2)+":"+("0"+d.getMinutes()).slice(-2);
 document.getElementById("data").textContent=DIAS[d.getDay()]+", "+d.getDate()+" de "+MESES[d.getMonth()]+" de "+d.getFullYear();}
relogio();setInterval(relogio,1000);
var N=%(manchetes)s,i=0,el=document.getElementById("noticia");
N=N.map(function(n){var e=function(s){return s.replace(/[&<>]/g,function(c){return{"&":"&amp;","<":"&lt;",">":"&gt;"}[c];});};return[e(n[0]),e(n[1])];});
function proxima(){if(!N.length){el.style.display="none";return;}
 el.style.opacity=0;setTimeout(function(){var n=N[i%%N.length];
 el.innerHTML="<b>"+n[0]+"</b>"+n[1];el.style.opacity=1;i++;},600);}
proxima();setInterval(proxima,12000);
var telas=%(ids)s,t=0,TROCA=%(troca)d;
function mostra(){for(var k=0;k<telas.length;k++){
 document.getElementById(telas[k]).className="tela"+(k==t?" ativa":"");
 document.getElementById("p"+k).className=(k==t?"on":"");}}
// Álbum de fotos (só existe quando a página de senha entrega as fotos criptografadas)
var ALBUM=window.__ALBUM||0,CHAVE=window.__CHAVE||null,ordem=[],pos=0,pronta=null,camada=0;
function embaralha(){ordem=[];for(var k=0;k<ALBUM;k++)ordem.push(k);
 for(var k=ordem.length-1;k>0;k--){var j=Math.floor(Math.random()*(k+1)),x=ordem[k];ordem[k]=ordem[j];ordem[j]=x;}pos=0;}
function nome(n){return "album/"+("00"+n).slice(-3)+".bin";}
function prepara(){if(!ALBUM||!CHAVE||!window.crypto||!crypto.subtle)return;
 if(pos>=ordem.length)embaralha();var n=ordem[pos++];
 var x=new XMLHttpRequest();x.open("GET",nome(n));x.responseType="arraybuffer";
 x.onload=function(){if(x.status!=200)return;var u=new Uint8Array(x.response);
  crypto.subtle.decrypt({name:"AES-GCM",iv:u.slice(0,12)},CHAVE,u.slice(12)).then(function(d){
   if(pronta)URL.revokeObjectURL(pronta);pronta=URL.createObjectURL(new Blob([d],{type:"image/jpeg"}));});};
 x.send();}
function mostraFoto(){if(!pronta)return false;camada=1-camada;
 var a=document.getElementById(camada?"foto-a":"foto-b"),b=document.getElementById(camada?"foto-b":"foto-a");
 a.src=pronta;pronta=null;a.className="on";b.className="";document.getElementById("t-foto").className="on";return true;}
function escondeFoto(){document.getElementById("t-foto").className="";}
var emFoto=false;
function passo(){
 if(!emFoto&&ALBUM&&mostraFoto()){emFoto=true;prepara();setTimeout(passo,15000);return;}
 emFoto=false;escondeFoto();t=(t+1)%%telas.length;mostra();setTimeout(passo,TROCA*1000);}
if(ALBUM){embaralha();prepara();}
mostra();setTimeout(passo,TROCA*1000);
function off(){var a=document.getElementById("off");if(a)a.style.display="inline";setTimeout(recarrega,60000);}
function recarrega(){
 if(location.protocol=="file:"){location.reload();return;}
 var x=new XMLHttpRequest();x.open("HEAD",location.pathname+"?t="+Date.now());x.timeout=15000;
 x.onload=function(){if(x.status==200){location.reload();}else{off();}};
 x.onerror=off;x.ontimeout=off;x.send();}
setTimeout(recarrega,5*60*1000);
</script></body></html>"""


# ---------------------------------------------------------------- versão para celular
def montar_celular(cfg, ctx):
    """Página vertical para celular: abas Hoje, Pessoas, Próximos, Mês e Colégio."""
    esc = html.escape
    hoje = date.today()
    cores = ctx["cores"]
    padrao = ctx["cor_familia"]
    pessoas = [(nome, cor) for nome, _, cor in cores["pessoas"]]
    cor_para_pessoa = {cor: nome for nome, cor in pessoas}

    def item(ev, mostrar_cat=True):
        cor = _cor(ev, cores, padrao)
        partes = []
        if ev.get("hora"):
            partes.append('<span class="h">%s</span>' % esc(ev["hora"]))
        partes.append('<span class="t">%s</span>' % esc(ev["titulo"]))
        if ev.get("valor"):
            partes.append('<span class="v">%s</span>' % esc(ev["valor"]))
        elif mostrar_cat and ev.get("categoria"):
            partes.append('<span class="c">%s</span>' % esc(ev["categoria"]))
        return '<div class="it" style="border-color:%s;background:%s22">%s</div>' % (
            esc(cor), esc(cor), "".join(partes))

    def dia_titulo(d):
        if d == hoje:
            return "Hoje"
        if d == hoje + timedelta(days=1):
            return "Amanhã"
        return "%s, %d/%02d" % (DIAS[d.weekday()], d.day, d.month)

    # HOJE
    evs_hoje = _ordena(ctx["dias"].get(hoje.isoformat(), []))
    total = sum(_num_valor(e["valor"]) or 0 for e in evs_hoje
                if e.get("valor") and _cor(e, cores, padrao) == cores.get("fin_cor"))
    aba_hoje = "".join(item(e) for e in evs_hoje) or '<p class="vazio">Nada marcado para hoje 🙂</p>'
    if total:
        aba_hoje += '<p class="total">Financeiro do dia: <b>%s</b></p>' % _fmt_real(total)
    if ctx.get("recados"):
        aba_hoje += '<h3>%s</h3>' % esc(cfg.get("planilha", "titulo", fallback="Recados"))
        aba_hoje += "".join('<div class="rec"><b>%s</b>%s</div>' % (
            esc(r[0]), (" — " + esc(" · ".join(r[1:]))) if len(r) > 1 else "") for r in ctx["recados"])

    # PESSOAS
    grupos = {n: [] for n, _ in pessoas}
    grupos["Família"], grupos["Contas"] = [], []
    for e in evs_hoje:
        cor = _cor(e, cores, padrao)
        if cores.get("fin_cor") and cor == cores["fin_cor"]:
            grupos["Contas"].append(e)
        else:
            grupos[cor_para_pessoa.get(cor, "Família")].append(e)
    cartoes = []
    for nome, cor in pessoas + [("Família", padrao), ("Contas", cores.get("fin_cor") or "#D62828")]:
        evs = grupos.get(nome, [])
        if nome in ("Família", "Contas") and not evs:
            continue
        if nome == "Contas":
            foto = '<div class="foto ini" style="background:%s">R$</div>' % esc(cor)
        elif nome == "Família":
            foto = '<div class="foto ini" style="background:%s">♥</div>' % esc(cor)
        else:
            foto = _foto(nome, cor, esc)
        corpo = "".join(item(e, False) for e in evs) or '<p class="livre">Livre ✨</p>'
        cartoes.append('<div class="pc" style="border-color:%s"><div class="pcab">%s<b>%s</b></div>%s</div>' % (
            esc(cor), foto, esc(nome), corpo))
    aba_pessoas = "".join(cartoes)

    # PRÓXIMOS 7 DIAS
    blocos = []
    for k in range(1, 8):
        d = hoje + timedelta(days=k)
        evs = _ordena(ctx["dias"].get(d.isoformat(), []))
        if evs:
            blocos.append('<h3>%s</h3>%s' % (esc(dia_titulo(d)), "".join(item(e) for e in evs)))
    aba_prox = "".join(blocos) or '<p class="vazio">Sem compromissos nos próximos dias</p>'

    # MÊS (lista dos dias com itens, de hoje em diante primeiro)
    ano, mes = ctx["mes_ano"], ctx["mes_mes"]
    dias_mes = sorted(k for k in ctx["mes_dias"] if ctx["mes_dias"][k])
    futuros = [k for k in dias_mes if k >= hoje.isoformat()]
    passados = [k for k in dias_mes if k < hoje.isoformat()]
    blocos = []
    for k in futuros + passados:
        d = date.fromisoformat(k)
        classe = ' class="passado"' if k < hoje.isoformat() else ""
        blocos.append('<div%s><h3>%s</h3>%s</div>' % (
            classe, esc(dia_titulo(d)), "".join(item(e) for e in _ordena(ctx["mes_dias"][k]))))
    aba_mes = ('<h2>%s de %d</h2>' % (MESES[mes - 1].capitalize(), ano)) + (
        "".join(blocos) or '<p class="vazio">Nada no mês</p>')

    # COLÉGIO
    blocos = []
    for e_c in ctx.get("escolas", []):
        nome = e_c["nome"]
        cor = dict(pessoas).get(nome, padrao)
        itens = e_c.get("itens") or []
        aulas = sorted([i for i in itens if i["dia"] == hoje.isoformat()
                        and i.get("tipo", "").lower().startswith("aula normal")], key=lambda i: i.get("hora", ""))
        fora = sorted([i for i in itens if not i.get("tipo", "").lower().startswith("aula normal")
                       and i["dia"] >= hoje.isoformat()], key=lambda i: (i["dia"], i.get("hora", "")))[:10]
        linhas = "".join('<div class="it" style="border-color:%s;background:%s22"><span class="h">%s</span>'
                         '<span class="t">%s</span></div>' % (esc(cor), esc(cor), esc(a.get("hora", "")), esc(a["titulo"]))
                         for a in aulas) or '<p class="livre">%s</p>' % (
            "Sem aulas hoje" if itens else "Aguardando ligação com o portal do colégio")
        ev = "".join('<div class="it" style="border-color:%s;background:#f1f4f7"><span class="h">%s</span>'
                     '<span class="t">%s</span><span class="c">%s</span></div>' % (
                         esc(cor), esc(date.fromisoformat(i["dia"]).strftime("%d/%m")), esc(i["titulo"]),
                         esc(i.get("tipo", ""))) for i in fora)
        blocos.append('<div class="pc" style="border-color:%s"><div class="pcab">%s<b>%s</b><small>%s</small></div>'
                      '<h4>Aulas de hoje</h4>%s%s</div>' % (
                          esc(cor), _foto(nome, cor, esc), esc(e_c.get("nome_completo", nome)),
                          esc(e_c.get("turma", "")), linhas, ('<h4>Próximos eventos</h4>' + ev) if ev else ""))
    aba_colegio = "".join(blocos) or '<p class="vazio">Colégio não configurado</p>'

    # clima e notícias
    clima_txt = ""
    if ctx.get("tempo"):
        t = ctx["tempo"]
        ic, desc = CLIMA.get(t["cod"], ("🌡️", ""))
        clima_txt = '%s %d° <small>%s</small>' % (ic, t["temp"], esc(desc))
    noticias = "".join('<li><b>%s</b> %s</li>' % (esc(n[0]), esc(n[1])) for n in ctx["noticias"][:12])

    # REMÉDIOS
    blocos = []
    for nome, cor, nome_plan, itens in _grupos_remedios(ctx, padrao):
        medico = next((i["medico"] for i in itens if i["medico"]), "")
        consulta = next((i["consulta"] for i in itens if i["consulta"]), "")
        info = esc(medico)
        if consulta:
            dc = date.fromisoformat(consulta)
            info += (" · " if info else "") + "consulta %02d/%02d" % (dc.day, dc.month)
        corpo = ""
        for chave, rotulo, icone in PERIODOS:
            doses = sorted([i for i in itens if i["periodo"] == chave], key=lambda i: i["hora"] or "99")
            if not doses:
                continue
            corpo += '<h4>%s %s</h4>' % (icone, esc(rotulo))
            corpo += "".join('<div class="it" style="border-color:%s;background:%s22"><span class="h">%s</span>'
                             '<span class="t">%s</span><span class="c">%s</span></div>' % (
                                 esc(cor), esc(cor), esc(i["hora"]), esc(i["remedio"]), esc(i["dose"])) for i in doses)
        obs = [("%s: %s" % (i["remedio"], i["obs"])) for i in itens if i["obs"]]
        if obs:
            corpo += '<p class="livre">📝 %s</p>' % esc(" · ".join(obs))
        blocos.append('<div class="pc" style="border-color:%s"><div class="pcab">%s<b>%s</b><small>%s</small></div>%s</div>' % (
            esc(cor), _foto(nome, cor, esc), esc(nome_plan), info, corpo))
    aba_rem = "".join(blocos)

    abas = [("hoje", "Hoje", aba_hoje), ("pessoas", "Pessoas", aba_pessoas), ("prox", "Próximos", aba_prox),
            ("mes", "Mês", aba_mes)]
    if aba_rem:
        abas.append(("rem", "Remédios", aba_rem))
    if ctx.get("escolas"):
        abas.append(("colegio", "Colégio", aba_colegio))
    if noticias:
        abas.append(("news", "Notícias", '<ul class="news">%s</ul>' % noticias))
    botoes = "".join('<button data-a="%s">%s</button>' % (k, esc(n)) for k, n, _ in abas)
    secoes = "".join('<section id="a-%s">%s</section>' % (k, c) for k, _, c in abas)
    aviso = ('<p class="aviso">⚠ %s</p>' % esc(" · ".join(ctx["avisos"]))) if ctx["avisos"] else ""

    return CELULAR % {
        "data": esc("%s, %d de %s" % (DIAS[hoje.weekday()], hoje.day, MESES[hoje.month - 1])),
        "clima": clima_txt, "botoes": botoes, "secoes": secoes, "aviso": aviso,
        "atualizado": datetime.now().strftime("%d/%m %H:%M"),
    }


CELULAR = """<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="Família">
<meta name="theme-color" content="#1d2733">
<title>Painel da Família</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{background:#f4f6f8;color:#1d2733;font:16px/1.35 -apple-system,"Segoe UI",Roboto,Arial,sans-serif;
 padding:env(safe-area-inset-top) 0 calc(70px + env(safe-area-inset-bottom))}
header{background:#1d2733;color:#fff;padding:14px 16px 12px}
header .d{font-size:19px;font-weight:600}
header .cl{font-size:15px;opacity:.85;margin-top:2px}
header small{opacity:.8}
main{padding:12px}
section{display:none}section.on{display:block}
h2{font-size:20px;margin:4px 0 10px}
h3{font-size:15px;color:#5f6c7b;margin:14px 0 6px;text-transform:uppercase;letter-spacing:.04em}
h4{font-size:14px;color:#5f6c7b;margin:10px 0 6px}
.it{display:flex;align-items:center;border-left:5px solid;border-radius:6px;padding:9px 10px;margin-bottom:7px}
.it>*+*{margin-left:10px}
.it .h{font-weight:700;white-space:nowrap}
.it .t{flex:1;font-weight:500;word-break:break-word}
.it .v{font-weight:700;white-space:nowrap}
.it .c{font-size:12px;color:#5f6c7b;background:#fff;border-radius:10px;padding:2px 8px;white-space:nowrap}
.total{text-align:right;margin:10px 2px;font-size:16px}.total b{color:#D62828}
.rec{background:#fff;border-radius:8px;padding:9px 10px;margin-bottom:6px}
.pc{background:#fff;border-radius:12px;border-top:5px solid;padding:12px;margin-bottom:12px;box-shadow:0 1px 2px #0001}
.pcab{display:flex;align-items:center;margin-bottom:10px}
.pcab b{font-size:18px;margin-left:12px}.pcab small{margin-left:8px;color:#5f6c7b}
.foto{width:52px;height:52px;border-radius:50%%;object-fit:cover;border:3px solid;flex:none}
.foto.ini{display:flex;align-items:center;justify-content:center;color:#fff;font-weight:700;font-size:20px;border:none}
.foto.grande{width:52px;height:52px}
.livre,.vazio{color:#8a96a3;padding:6px 2px}
.passado{opacity:.55}
.news{list-style:none}.news li{background:#fff;border-radius:8px;padding:10px;margin-bottom:7px}
.news b{color:#c0392b}
.aviso{color:#b86e00;font-size:13px;margin-top:10px}
.rod{color:#8a96a3;font-size:12px;text-align:center;margin:16px 0}
nav{position:fixed;left:0;right:0;bottom:0;background:#fff;border-top:1px solid #e1e6eb;display:flex;
 padding:6px 4px calc(6px + env(safe-area-inset-bottom));overflow-x:auto}
nav button{flex:1;border:0;background:none;font:600 13px -apple-system,Roboto,sans-serif;color:#5f6c7b;
 padding:10px 4px;border-radius:8px;white-space:nowrap}
nav button.on{background:#1d2733;color:#fff}
</style></head><body>
<header><div class="d">%(data)s</div><div class="cl">%(clima)s</div></header>
<main>%(secoes)s%(aviso)s<p class="rod">atualizado em %(atualizado)s</p></main>
<nav>%(botoes)s</nav>
<script>
function abre(k){var s=document.getElementsByTagName("section"),b=document.querySelectorAll("nav button");
 for(var i=0;i<s.length;i++){s[i].className=(s[i].id=="a-"+k?"on":"");}
 for(var j=0;j<b.length;j++){b[j].className=(b[j].getAttribute("data-a")==k?"on":"");}
 try{sessionStorage.setItem("aba",k);}catch(e){} window.scrollTo(0,0);}
var bs=document.querySelectorAll("nav button");
for(var i=0;i<bs.length;i++){bs[i].onclick=function(){abre(this.getAttribute("data-a"));};}
var ini="hoje";try{ini=sessionStorage.getItem("aba")||"hoje";}catch(e){}
if(!document.getElementById("a-"+ini))ini="hoje";abre(ini);
// atualiza ao voltar para o app e a cada 10 min
var carregado=Date.now();
function talvez(){if(Date.now()-carregado>10*60*1000)location.reload();}
document.addEventListener("visibilitychange",function(){if(!document.hidden)talvez();});
setInterval(talvez,60000);
</script></body></html>"""


# ---------------------------------------------------------------- principal
def main(sem_financeiro=False):
    """sem_financeiro=True gera a versão "só agenda": sem contas, valores nem totais."""
    cfg = ler_ini()
    cache = ler_cache()
    avisos = []
    hoje = date.today()
    cores = ler_cores(cfg)
    cor_familia = cfg.get("planilha_familia", "cor", fallback="#9B6BD9")

    # período: mês atual inteiro + próximos 8 dias
    ini_mes = hoje.replace(day=1)
    fim_mes = (ini_mes + timedelta(days=32)).replace(day=1)
    fim = max(fim_mes, hoje + timedelta(days=9))
    ini_dt = datetime.combine(ini_mes, datetime.min.time())
    fim_dt = datetime.combine(fim, datetime.min.time())

    extras = []   # eventos de agendas ICS, escola e planilha genérica
    for secao in cfg.sections():
        if not secao.lower().startswith("agenda:"):
            continue
        nome = secao.split(":", 1)[1].strip()
        url = cfg.get(secao, "url", fallback="").strip()
        if not url:
            continue
        evs = atualizar(cache, "agenda:" + nome, "agenda",
                        lambda u=url: eventos_ics(u, ini_dt, fim_dt), avisos, nome) or []
        for e in evs:
            extras.append(dict(e, _agenda=nome, _cor=cfg.get(secao, "cor", fallback="#4A90D9")))

    for secao in cfg.sections():
        if not secao.lower().startswith("agenda_planilha"):
            continue
        url_ap = cfg.get(secao, "url", fallback="").strip()
        if not url_ap:
            continue
        if cfg.get(secao, "aba", fallback="").strip():
            PLANILHA_ABA[url_ap] = cfg.get(secao, "aba").strip()
        nome_ap = cfg.get(secao, "nome", fallback="Família").strip()
        evs = atualizar(cache, secao, "agenda",
                        lambda u=url_ap: agenda_da_planilha(u, ini_mes, fim), avisos, nome_ap) or []
        for e in evs:
            extras.append(dict(e, _agenda=nome_ap, _cor=cfg.get(secao, "cor", fallback=cor_familia)))

    if cfg.has_section("escola") and cfg.get("escola", "ativo", fallback="nao").lower().startswith("s"):
        evs = atualizar(cache, "escola", "escola", lambda: agenda_escola(cfg), avisos, "Escola") or []
        for e in evs:
            extras.append(dict(e, _agenda="Escola", _cor=cfg.get("escola", "cor", fallback="#2EAD5B")))

    # planilha da família (RESUMO = dia, PLANNER MENSAL = mês)
    dias, mes_dias = {}, {}
    remedios = []
    mes_ano, mes_mes = hoje.year, hoje.month
    if cfg.has_section("planilha_familia") and cfg.get("planilha_familia", "url", fallback="").strip():
        pf = cfg["planilha_familia"]
        url_f = pf.get("url").strip()
        mostrar = not pf.get("mostrar_valores", "sim").strip().lower().startswith("n")
        fam = atualizar(cache, "planilha_familia", "planilha",
                        lambda: ler_planilha_familia(url_f, pf.get("aba_dia", "RESUMO"),
                                                     pf.get("aba_mes", "PLANNER MENSAL"), mostrar,
                                                     pf.get("aba_remedios", "MEDICAMENTOS")),
                        avisos, "Planilha da família")
        if fam:
            remedios = fam.get("remedios", [])
            p = fam["planner"]
            mes_ano, mes_mes = p["ano"], p["mes"]
            for k, lista in p["dias"].items():
                mes_dias.setdefault(k, []).extend(lista)
            fresco = fam.get("data_resumo") == hoje.isoformat()
            if fresco:
                for e in fam["resumo"]:
                    dias.setdefault(e["dia"], []).append(e)
            else:
                # RESUMO não foi recalculado hoje: usa o PLANNER (que é por data)
                for k, lista in p["dias"].items():
                    dias.setdefault(k, []).extend(lista)
                if fam.get("data_resumo"):
                    d0 = date.fromisoformat(fam["data_resumo"])
                    avisos.append("RESUMO da planilha é de %02d/%02d — usando o PLANNER" % (d0.day, d0.month))

    for e in extras:
        dias.setdefault(e["dia"], []).append(e)
        if e["dia"][:7] == "%04d-%02d" % (mes_ano, mes_mes):
            mes_dias.setdefault(e["dia"], []).append(e)

    noticias = []
    if cfg.has_section("noticias"):
        listas = []
        for nome, url in cfg.items("noticias"):
            if url.strip():
                t = atualizar(cache, "rss:" + nome, "noticias", lambda u=url.strip(): manchetes(u), avisos, nome)
                listas.append([[nome, x] for x in (t or [])])
        for k in range(max([len(l) for l in listas] or [0])):
            for l in listas:
                if k < len(l):
                    noticias.append(l[k])

    recados = None
    if cfg.has_section("planilha") and cfg.get("planilha", "url", fallback="").strip():
        url_p = cfg.get("planilha", "url").strip()
        if cfg.get("planilha", "aba", fallback="").strip():
            PLANILHA_ABA[url_p] = cfg.get("planilha", "aba").strip()
        recados = atualizar(cache, "planilha", "planilha", lambda: ler_planilha(url_p), avisos,
                            cfg.get("planilha", "titulo", fallback="Recados")) or []

    tempo = None
    lat = cfg.get("geral", "latitude", fallback="").strip()
    lon = cfg.get("geral", "longitude", fallback="").strip()
    if lat and lon:
        tempo = atualizar(cache, "clima", "clima", lambda: clima(lat, lon), avisos, "Clima")

    # telas do colégio: uma por seção [colegio:Nome] (a leitura do portal entra em seguida)
    escolas = []
    for secao in cfg.sections():
        if secao.lower().startswith("colegio:"):
            nome_c = secao.split(":", 1)[1].strip()
            dados_c = (cache.get("colegio:" + nome_c) or {}).get("dados") or {}
            escolas.append({"nome": nome_c, "nome_completo": cfg.get(secao, "nome_completo", fallback=nome_c),
                            "turma": cfg.get(secao, "turma", fallback=""), "itens": dados_c.get("itens", [])})

    if sem_financeiro:
        def _e_financeiro(ev):
            return bool(cores.get("fin_cor")) and cor_do_evento(ev, {"nome": ev.get("_agenda", ""),
                                                                    "cor": ev.get("_cor", cor_familia)}, cores) == cores["fin_cor"]

        def _limpa(mapa):
            novo = {}
            for k, lista in mapa.items():
                fica = [dict(e, valor="") for e in lista if not _e_financeiro(e)]
                if fica:
                    novo[k] = fica
            return novo
        dias, mes_dias = _limpa(dias), _limpa(mes_dias)
        if recados:
            recados = [r for r in recados if not _e_financeiro({"titulo": " ".join(r)})]
        cores = dict(cores, fin_cor=None)     # some da legenda e da coluna "Contas"
        if cfg.get("planilha_familia", "remedios_na_agenda", fallback="sim").strip().lower().startswith("n"):
            remedios = []

    ctx = {"cores": cores, "cor_familia": cor_familia, "dias": dias, "mes_dias": mes_dias,
           "mes_ano": mes_ano, "mes_mes": mes_mes, "recados": recados, "noticias": noticias,
           "tempo": tempo, "escolas": escolas, "remedios": remedios, "avisos": [a if a.startswith("RESUMO") else "sem atualizar: " + a for a in avisos]}
    gravar_atomico(ARQ_HTML, montar_html(cfg, ctx))
    gravar_atomico(ARQ_CEL, montar_celular(cfg, ctx))
    gravar_atomico(ARQ_CACHE, json.dumps(cache, ensure_ascii=False))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--testar-planilha":
        _cfg = ler_ini()
        try:
            if _cfg.has_section("planilha_familia") and _cfg.get("planilha_familia", "url", fallback="").strip():
                _pf = _cfg["planilha_familia"]
                testar_familia(_pf.get("url").strip(), _pf.get("aba_dia", "RESUMO"),
                               _pf.get("aba_mes", "PLANNER MENSAL"))
            else:
                _url = sys.argv[2] if len(sys.argv) > 2 else ""
                for _s in _cfg.sections():
                    if not _url and _s.lower().startswith("agenda_planilha"):
                        _url = _cfg.get(_s, "url", fallback="").strip()
                if not _url:
                    sys.exit("Coloque o link em [planilha_familia] no painel.ini")
                testar_planilha(_url)
        except Exception as _e:  # noqa
            print("ERRO ao ler a planilha:", _e)
            sys.exit(1)
        sys.exit(0)
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        log(traceback.format_exc())
        sys.exit(1)
