# -*- coding: utf-8 -*-
"""
PAINEL DA FAMÍLIA — versão na nuvem (GitHub)

Roda no GitHub a cada 30 minutos:
  1. recria o painel.ini e as fotos a partir dos "segredos" do GitHub;
  2. gera o painel (parede) e a versão de celular;
  3. coloca as fotos dentro das páginas;
  4. CRIPTOGRAFA tudo com a senha da família (AES-256-GCM, chave PBKDF2);
  5. grava  site/index.html : uma tela de senha que abre o painel certo
     (celular ou tela grande) depois de digitar a senha.

Segredos usados (Settings > Secrets and variables > Actions):
  PAINEL_INI    conteúdo do painel.ini
  PAINEL_FOTOS  fotos (texto gerado pelo preparar_nuvem.command)
  PAINEL_SENHA  senha da família (painel completo)
  PAINEL_SENHA_AGENDA  senha da versão "só agenda", sem financeiro (opcional)
  PAINEL_ALBUM  link da pasta de fotos no OneDrive (só aparece na versão "só agenda")
"""

import base64
import hashlib
import json
import os
import re
import sys

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

PASTA = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.join(PASTA, "site")
ITERACOES = 250000


def preparar():
    ini = os.environ.get("PAINEL_INI", "")
    if not ini.strip():
        sys.exit("Falta o segredo PAINEL_INI")
    with open(os.path.join(PASTA, "painel.ini"), "w", encoding="utf-8") as f:
        f.write(ini)
    fotos = os.environ.get("PAINEL_FOTOS", "").strip()
    os.makedirs(os.path.join(PASTA, "fotos"), exist_ok=True)
    if fotos:
        try:
            mapa = json.loads(fotos)
        except ValueError:
            mapa = json.loads(base64.b64decode(fotos))
        for nome, b64 in mapa.items():
            nome = os.path.basename(nome)
            with open(os.path.join(PASTA, "fotos", nome), "wb") as f:
                f.write(base64.b64decode(b64))


def embutir_fotos(texto):
    def troca(m):
        caminho = os.path.join(PASTA, "fotos", os.path.basename(m.group(1)))
        if not os.path.exists(caminho):
            return m.group(0)
        tipo = "png" if caminho.lower().endswith(".png") else "jpeg"
        with open(caminho, "rb") as f:
            dados = base64.b64encode(f.read()).decode()
        return 'src="data:image/%s;base64,%s"' % (tipo, dados)
    return re.sub(r'src="fotos/([^"]+)"', troca, texto)


def cifrar(chave, texto):
    nonce = os.urandom(12)
    dados = AESGCM(chave).encrypt(nonce, texto.encode("utf-8"), None)
    return base64.b64encode(nonce + dados).decode()


CARREGADOR = r"""<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="Família">
<meta name="theme-color" content="#1d2733">
<meta name="robots" content="noindex,nofollow">
<link rel="manifest" href="/painel/manifest.json">
<link rel="apple-touch-icon" href="/painel/icone.png">
<title>Painel da Família</title>
<style>
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
 background:#1d2733;font:17px -apple-system,"Segoe UI",Roboto,Arial,sans-serif;color:#fff}
form{width:min(340px,86vw);text-align:center}
h1{font-size:24px;margin:0 0 6px}p{opacity:.75;margin:0 0 22px}
input{width:100%;box-sizing:border-box;font-size:18px;padding:14px;border-radius:10px;border:0;margin-bottom:12px}
button{width:100%;font-size:18px;font-weight:600;padding:14px;border-radius:10px;border:0;background:#f0b429;color:#1d2733}
#erro{color:#ff8a80;min-height:22px;margin-top:10px}
#carregando{display:none}
</style></head><body>
<form id="f"><div id="carregando">Abrindo…</div>
<div id="pedir"><h1>🏠 Painel da Família</h1><p>Digite a senha da família</p>
<input id="s" type="password" autocomplete="current-password" placeholder="Senha" autofocus>
<button>Entrar</button><div id="erro"></div></div></form>
<script>
var SAL="__SAL__", ITER=__ITER__, GRANDE="__GRANDE__", CELULAR="__CELULAR__", ALBUM_N=__ALBUM__;
function b64(s){var b=atob(s),u=new Uint8Array(b.length);for(var i=0;i<b.length;i++)u[i]=b.charCodeAt(i);return u;}
function ub64(u){var s="";for(var i=0;i<u.length;i++)s+=String.fromCharCode(u[i]);return btoa(s);}
function celular(){return Math.min(screen.width,screen.height)<700;}
function abrir(chave){
  var cel=celular();var pacote=b64(cel?CELULAR:GRANDE);
  if(!cel&&ALBUM_N){window.__CHAVE=chave;window.__ALBUM=ALBUM_N;}
  return crypto.subtle.decrypt({name:"AES-GCM",iv:pacote.slice(0,12)},chave,pacote.slice(12)).then(function(d){
    trocar(new TextDecoder().decode(d));});
}
// Troca a página inteira pelo painel (sem document.write, que falha em alguns Chrome)
function trocar(html){
  var novo=new DOMParser().parseFromString(html,"text/html");
  var raiz=document.importNode(novo.documentElement,true);
  document.replaceChild(raiz,document.documentElement);
  var ss=raiz.getElementsByTagName("script"),lista=[];
  for(var i=0;i<ss.length;i++)lista.push(ss[i]);
  for(var j=0;j<lista.length;j++){var n=document.createElement("script");n.text=lista[j].text;
    lista[j].parentNode.replaceChild(n,lista[j]);}
}
function chaveDaSenha(senha){
  return crypto.subtle.importKey("raw",new TextEncoder().encode(senha),"PBKDF2",false,["deriveBits"]).then(function(k){
    return crypto.subtle.deriveBits({name:"PBKDF2",salt:b64(SAL),iterations:ITER,hash:"SHA-256"},k,256);});
}
function importar(bits){return crypto.subtle.importKey("raw",bits,"AES-GCM",false,["decrypt"]);}
function mostrarPedido(msg){document.getElementById("carregando").style.display="none";
  document.getElementById("pedir").style.display="block";document.getElementById("erro").textContent=msg||"";}
var guardada=null;try{guardada=localStorage.getItem("painel-chave");}catch(e){}
if(guardada){document.getElementById("pedir").style.display="none";document.getElementById("carregando").style.display="block";
  importar(b64(guardada)).then(abrir).catch(function(){try{localStorage.removeItem("painel-chave");}catch(e){}mostrarPedido("A senha mudou. Digite a nova senha.");});}
document.getElementById("f").onsubmit=function(ev){ev.preventDefault();
  var senha=document.getElementById("s").value;if(!senha)return;
  document.getElementById("erro").textContent="Conferindo…";
  chaveDaSenha(senha).then(function(bits){
    return importar(bits).then(function(k){return abrir(k).then(function(){
      try{localStorage.setItem("painel-chave",ub64(new Uint8Array(bits)));}catch(e){}});});
  }).catch(function(){mostrarPedido("Senha incorreta.");});
};
</script></body></html>"""


def icone():
    """Ícone simples (casinha) em PNG para a tela inicial."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None
    im = Image.new("RGB", (512, 512), (29, 39, 51))
    d = ImageDraw.Draw(im)
    d.polygon([(256, 96), (96, 240), (416, 240)], fill=(240, 180, 41))
    d.rectangle([136, 240, 376, 416], fill=(240, 180, 41))
    d.rectangle([226, 310, 286, 416], fill=(29, 39, 51))
    caminho = os.path.join(SITE, "icone.png")
    im.save(caminho)
    return caminho


MAX_FOTOS = 40
EXT_IMG = (".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp")


def _listar_onedrive(url, s):
    """Lista os arquivos de uma pasta compartilhada do OneDrive, sem login.
    Tenta 2 caminhos: a API pública antiga e, se ela recusar (401), o acesso
    anônimo usado pelo próprio site do OneDrive ("badger")."""
    b64 = base64.urlsafe_b64encode(url.strip().encode()).decode().rstrip("=")
    erros = []

    # 1) API pública antiga
    try:
        base = "https://api.onedrive.com/v1.0/shares/u!%s" % b64
        itens, prox = [], base + "/root/children?$top=200"
        while prox:
            r = s.get(prox, timeout=60)
            r.raise_for_status()
            j = r.json()
            itens += j.get("value", [])
            prox = j.get("@odata.nextLink")
        return [(i, i.get("@content.downloadUrl") or base + "/items/%s/content" % i["id"], {}) for i in itens]
    except Exception as e:  # noqa
        erros.append("api antiga: %s" % e)

    # 2) acesso anônimo do site do OneDrive ("badger"): tenta várias formas
    try:
        t = s.post("https://api-badgerp.svc.ms/v1.0/token", timeout=30,
                   json={"appId": "5cbed6ac-a083-4e14-b191-b4ba07653de2"})
        t.raise_for_status()
        token = t.json()["token"]
    except Exception as e:  # noqa
        erros.append("token anônimo: %s" % e)
        raise RuntimeError(" | ".join(erros))
    cab = {"Authorization": "Badger " + token, "Prefer": "autoredeem"}
    api = "https://my.microsoftpersonalcontent.com/_api/v2.0"

    # o link curto (1drv.ms) e o endereço para onde ele redireciona
    codigos = [b64]
    try:
        r0 = s.get(url.strip(), allow_redirects=True, timeout=30)
        for h in [x.headers.get("Location", "") for x in r0.history] + [r0.url]:
            if h and h != url.strip():
                c = base64.urlsafe_b64encode(h.encode()).decode().rstrip("=")
                if c not in codigos:
                    codigos.append(c)
            from urllib.parse import urlparse, parse_qs, unquote
            red = parse_qs(urlparse(h).query).get("redeem", [""])[0]
            if red and red not in codigos:
                codigos.append(red.rstrip("="))
    except Exception as e:  # noqa
        erros.append("redirecionamento: %s" % e)

    caminhos = ["/shares/u!%s/driveitem/children?$top=200",
                "/shares/u!%s/root/children?$top=200",
                "/shares/u!%s/driveitem?$expand=children",
                "/shares/u!%s/items/root/children"]
    for cod in codigos:
        for cam in caminhos:
            u = api + cam % cod
            try:
                r = s.get(u, headers=cab, timeout=60)
                if r.status_code != 200:
                    erros.append("%s -> %d" % (cam.split("/", 3)[-1][:28], r.status_code))
                    continue
                j = r.json()
                itens = list(j.get("value", j.get("children", [])))
                prox = j.get("@odata.nextLink") or j.get("children@odata.nextLink")
                while prox:
                    r = s.get(prox, headers=cab, timeout=60)
                    r.raise_for_status()
                    itens += r.json().get("value", [])
                    prox = r.json().get("@odata.nextLink")
                print("  OneDrive: listagem obtida por %s" % cam.split("?")[0].replace("%s", "…"))
                saida = []
                for i in itens:
                    link = i.get("@content.downloadUrl") or i.get("@microsoft.graph.downloadUrl")
                    drive = (i.get("parentReference") or {}).get("driveId")
                    if link:
                        saida.append((i, link, {}))
                    elif drive:
                        saida.append((i, api + "/drives/%s/items/%s/content" % (drive, i["id"]), cab))
                    else:
                        saida.append((i, api + "/shares/u!%s/items/%s/content" % (cod, i["id"]), cab))
                return saida
            except Exception as e:  # noqa
                erros.append(str(e)[:80])
    raise RuntimeError(" | ".join(erros))


def baixar_album(url):
    """Baixa as fotos de uma PASTA compartilhada do OneDrive ("Qualquer pessoa com
    o link pode ver"). Devolve até MAX_FOTOS fotos (bytes JPEG já reduzidos para
    a tela), das mais recentes para as mais antigas."""
    import io
    import requests
    from PIL import Image, ImageOps
    try:
        from pillow_heif import register_heif_opener
        register_heif_opener()          # fotos .HEIC do iPhone
    except ImportError:
        pass
    s = requests.Session()
    s.headers["User-Agent"] = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                               "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36")
    lista = _listar_onedrive(url, s)
    fotos = [x for x in lista if "file" in x[0] and x[0].get("name", "").lower().endswith(EXT_IMG)]
    fotos.sort(key=lambda x: x[0].get("lastModifiedDateTime", ""), reverse=True)
    saida = []
    for item, link, cab in fotos[:MAX_FOTOS]:
        try:
            r = s.get(link, headers=cab, timeout=120)
            r.raise_for_status()
            im = ImageOps.exif_transpose(Image.open(io.BytesIO(r.content))).convert("RGB")
            im.thumbnail((1600, 1600))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=78, optimize=True)
            saida.append(buf.getvalue())
        except Exception as e:  # noqa
            print("  foto ignorada (%s): %s" % (item.get("name"), e))
    print("Álbum: %d foto(s) preparada(s) de %d encontrada(s)" % (len(saida), len(fotos)))
    return saida


def publicar(pasta, senha, grande, cel, rotulo, album=None):
    repo = os.environ.get("GITHUB_REPOSITORY", "painel-familia")
    base = "painel-familia|" + repo + ("" if rotulo == "completo" else "|" + rotulo)
    sal = hashlib.sha256(base.encode()).digest()[:16]
    chave = hashlib.pbkdf2_hmac("sha256", senha.encode("utf-8"), sal, ITERACOES, 32)
    os.makedirs(pasta, exist_ok=True)
    pagina = (CARREGADOR.replace("__SAL__", base64.b64encode(sal).decode())
              .replace("__ITER__", str(ITERACOES))
              .replace("__GRANDE__", cifrar(chave, grande))
              .replace("__CELULAR__", cifrar(chave, cel))
              .replace('"painel-chave"', '"painel-chave"' if rotulo == "completo" else '"painel-chave-%s"' % rotulo)
              .replace("__ALBUM__", str(len(album or []))))
    if album:
        destino = os.path.join(pasta, "album")
        os.makedirs(destino, exist_ok=True)
        for n, foto in enumerate(album):
            nonce = os.urandom(12)
            with open(os.path.join(destino, "%03d.bin" % n), "wb") as f:
                f.write(nonce + AESGCM(chave).encrypt(nonce, foto, None))
    with open(os.path.join(pasta, "index.html"), "w", encoding="utf-8") as f:
        f.write(pagina)


def gerar(sem_financeiro):
    import gerar_painel
    gerar_painel.main(sem_financeiro=sem_financeiro)
    with open(os.path.join(PASTA, "painel.html"), encoding="utf-8") as f:
        grande = embutir_fotos(f.read()).replace("cursor:none", "cursor:default")
    with open(os.path.join(PASTA, "celular.html"), encoding="utf-8") as f:
        cel = embutir_fotos(f.read())
    return grande, cel


def main():
    senha = os.environ.get("PAINEL_SENHA", "")
    if len(senha) < 10:
        sys.exit("O segredo PAINEL_SENHA precisa ter pelo menos 10 caracteres")
    preparar()
    sys.path.insert(0, PASTA)

    # 1) painel completo (com financeiro)  ->  /painel/
    grande, cel = gerar(False)
    publicar(SITE, senha, grande, cel, "completo")

    # 2) só agenda, sem nada financeiro  ->  /painel/agenda/   (senha própria)
    senha_agenda = os.environ.get("PAINEL_SENHA_AGENDA", "")
    if len(senha_agenda) >= 6:
        grande, cel = gerar(True)
        album = []
        url_album = os.environ.get("PAINEL_ALBUM", "").strip()
        if url_album:
            try:
                album = baixar_album(url_album)
            except Exception as e:  # noqa
                print("Álbum não carregado: %s" % e)
        publicar(os.path.join(SITE, "agenda"), senha_agenda, grande, cel, "agenda", album)
        print("Versão só agenda publicada em /agenda/")
    else:
        print("Sem PAINEL_SENHA_AGENDA: versão só agenda não publicada")

    with open(os.path.join(SITE, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump({"name": "Painel da Família", "short_name": "Família", "start_url": ".",
                   "display": "standalone", "background_color": "#1d2733", "theme_color": "#1d2733",
                   "icons": [{"src": "icone.png", "sizes": "512x512", "type": "image/png"}]}, f)
    icone()
    with open(os.path.join(SITE, "robots.txt"), "w") as f:
        f.write("User-agent: *\nDisallow: /\n")
    print("Painel gerado e criptografado em site/")


if __name__ == "__main__":
    main()
