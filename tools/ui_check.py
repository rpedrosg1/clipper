"""UI regression check: drives headless Chrome (DevTools protocol) against the running stack.

Needs `docker compose up` running and Google Chrome installed. Uses an isolated temporary Chrome
profile. Creates temporary moments (live updates, keyboard shortcuts) and deletes them; it never
changes the rating of a real moment, because someone may be using the app at the same time.

Usage (from the repo root):
  backend/.venv/bin/python tools/ui_check.py .env /tmp/ui-screens
"""
import asyncio
import base64
import json
import pathlib
import subprocess
import sys
import tempfile
import time
import urllib.request

from websockets.asyncio.client import connect

ENV = {}
for line in pathlib.Path(sys.argv[1]).read_text().splitlines():
    if "=" in line and not line.lstrip().startswith("#"):
        k, v = line.split("=", 1)
        ENV[k.strip()] = v.split(" #")[0].strip()
OUT = pathlib.Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)
BASE = "http://localhost:8080"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PORT = 9333
INSERT_TEST_MOMENT = """
import asyncio
from datetime import datetime, timedelta, timezone
from sqlalchemy import select
from app.config import get_settings
from app.db import make_engine, make_session_factory
from app.models import DetectedEvent, Streamer
from app.services.events import make_bus
s = get_settings(); sf = make_session_factory(make_engine(s.database_url))
with sf() as db:
    st = db.scalars(select(Streamer)).first(); now = datetime.now(timezone.utc)
    db.add(DetectedEvent(streamer_id=st.id, platform=st.platform, event_at=now, window_start=now - timedelta(seconds=40),
        window_end=now + timedelta(seconds=15), event_type='combined', signals={}, confidence=0.5, engagement=0.99,
        status='DETECTED', error='TESTE-UI'))
    db.commit()
asyncio.run(make_bus(s.redis_url).publish('event.detected', {'id': 'ui-test'}))
"""
INSERT_SHORTCUT_MOMENT = """
from datetime import datetime, timedelta, timezone
from sqlalchemy import select
from app.config import get_settings
from app.db import make_engine, make_session_factory
from app.models import DetectedEvent
sf = make_session_factory(make_engine(get_settings().database_url))
with sf() as db:
    real = db.scalars(select(DetectedEvent).where(DetectedEvent.footage_path.is_not(None))).first()
    if real is None:
        print('none')
    else:
        now = datetime.now(timezone.utc)
        e = DetectedEvent(streamer_id=real.streamer_id, platform=real.platform, event_at=now,
            window_start=now - timedelta(seconds=40), window_end=now + timedelta(seconds=15), event_type='combined',
            signals={}, confidence=0.5, engagement=0.99, status='DETECTED', error='TESTE-UI',
            footage_path=real.footage_path)
        db.add(e); db.commit(); print(e.id)
"""
DELETE_TEST_MOMENT = """
from sqlalchemy import delete
from app.config import get_settings
from app.db import make_engine, make_session_factory
from app.models import DetectedEvent
sf = make_session_factory(make_engine(get_settings().database_url))
with sf() as db:
    db.execute(delete(DetectedEvent).where(DetectedEvent.error == 'TESTE-UI')); db.commit()
"""


class Page:
    def __init__(self, ws):
        self.ws, self.n = ws, 0

    async def send(self, method, **params):
        self.n += 1
        my = self.n
        await self.ws.send(json.dumps({"id": my, "method": method, "params": params}))
        while True:
            msg = json.loads(await self.ws.recv())
            if msg.get("id") == my:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg.get("result", {})

    async def js(self, expr):
        r = await self.send("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"].get("text"))
        return r["result"].get("value")

    async def goto(self, url, wait=2.5):
        await self.send("Page.navigate", url=url)
        await asyncio.sleep(wait)

    async def shot(self, name):
        data = await self.send("Page.captureScreenshot", format="png")
        (OUT / name).write_bytes(base64.b64decode(data["data"]))

    async def key(self, key, code, vk):
        for t in ("keyDown", "keyUp"):
            await self.send("Input.dispatchKeyEvent", type=t, key=key, code=code, windowsVirtualKeyCode=vk)

    async def click_at(self, x, y):
        for t in ("mousePressed", "mouseReleased"):
            await self.send("Input.dispatchMouseEvent", type=t, x=x, y=y, button="left", clickCount=1)


def live_drawn(sel):
    """JS: the live preview canvas inside `sel` has a picture (not all black)."""
    return (f"(() => {{ const c = document.querySelector('{sel} canvas'); if (!c) return false;"
            " const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let s = 0;"
            " for (let i = 0; i < d.length; i += 400) s += d[i] + d[i + 1] + d[i + 2]; return s > 0; })()")


def live_hash(sel):
    return (f"(() => {{ const d = document.querySelector('{sel} canvas').getContext('2d').getImageData(0, 0, 360, 640).data;"
            " let h = 0; for (let i = 0; i < d.length; i += 97) h = (h * 31 + d[i]) | 0; return h; })()")


def live_time(sel):
    return f"document.querySelector('{sel} video')?.currentTime ?? -1"


async def main():
    profile = tempfile.mkdtemp(prefix="clipper-ui-")
    chrome = subprocess.Popen([CHROME, "--headless=new", f"--remote-debugging-port={PORT}", f"--user-data-dir={profile}",
                               "--window-size=1400,1000", "--no-first-run", "--mute-audio", "about:blank"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    results = []

    def check(name, ok):
        results.append((name, bool(ok)))
        print(("OK   " if ok else "FAIL ") + name)

    try:
        for _ in range(50):
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json"))
                ws_url = next(t["webSocketDebuggerUrl"] for t in tabs if t["type"] == "page")
                break
            except Exception:
                time.sleep(0.2)
        async with connect(ws_url, max_size=50_000_000) as ws:
            p = Page(ws)
            await p.send("Page.enable")
            await p.send("Runtime.enable")
            await p.send("Emulation.setDeviceMetricsOverride", width=1400, height=1000, deviceScaleFactor=1, mobile=False)

            await p.goto(BASE + "/login")
            await p.js(f"""(() => {{
              const set = (sel, v) => {{ const el = document.querySelector(sel); el.value = v; el.dispatchEvent(new Event('input')); }};
              set('input[name=username]', {json.dumps(ENV['ADMIN_USERNAME'])});
              set('input[name=password]', {json.dumps(ENV['ADMIN_PASSWORD'])});
              document.querySelector('form.login button[type=submit]').click();
            }})()""")
            await asyncio.sleep(2.5)
            check("login", await p.js("location.pathname") == "/")
            check("visão geral mostra 'Por avaliar'", await p.js("[...document.querySelectorAll('main h2')].some(h => h.innerText.trim() === 'Por avaliar')"))
            check("pontuação sem espaços a mais (números de largura fixa só nos números)",
                  await p.js("getComputedStyle(document.body).fontVariantNumeric === 'normal'"))
            check("visão geral: caminho do momento ao YouTube com 4 passos e ligações",
                  await p.js("document.querySelectorAll('.pipeline li a[href]').length === 4"))
            check("menu: Agenda, Publicações, Canais e contas, Deteção, Histórico de diretos",
                  await p.js("['Agenda', 'Publicações', 'Canais e contas', 'Deteção', 'Histórico de diretos'].every(t => "
                             "[...document.querySelectorAll('nav a')].some(a => a.innerText.trim().startsWith(t)))"))
            # Publicações: only looked at (nothing is sent or retried)
            await p.goto(BASE + "/publicacoes")
            check("Publicações: tabela com canal, visibilidade e onde ver",
                  await p.js("['Canal', 'Visibilidade', 'Onde ver'].every(t => document.querySelector('main thead').innerText.includes(t))"))
            await p.shot("1b-publicacoes.png")
            # Agenda: only looked at and ticked in the draft; "Agendar" is never pressed
            await p.goto(BASE + "/agenda")
            check("Agenda: secções 'Agendar vários' e 'Marcados'",
                  await p.js("['Agendar vários', 'Marcados'].every(t => [...document.querySelectorAll('main h2')].some(h => h.innerText.trim() === t))"))
            boxes = await p.js("document.querySelectorAll('.plan-list input[type=checkbox]').length")
            if boxes:
                await p.js("document.querySelector('.plan-all input').click()")
                await asyncio.sleep(0.4)
                check(f"Agenda: escolher {boxes} clips mostra {boxes} horas propostas (sem agendar)",
                      await p.js("document.querySelectorAll('.plan-preview li').length") == boxes)
            await p.shot("1c-agenda.png")
            await p.goto(BASE + "/")
            check("atividade sem nomes técnicos (recording./moment.)",
                  not await p.js("/\\b(recording|moment|integration)\\.[a-z_.]+/.test(document.querySelector('main').innerText)"))
            await p.shot("1-visao-geral.png")

            await p.goto(BASE + "/integracoes")
            chat_cell = await p.js("""[...document.querySelectorAll('main table tr')]
              .find(r => r.innerText.startsWith('Twitch'))?.children[3]?.innerText.trim() ?? null""")
            check(f"Integrações: chat da Twitch não aparece como indisponível ({chat_cell!r})",
                  chat_cell in ("Ligado", "Por ligar"))
            await p.shot("0-integracoes.png")
            await p.goto(BASE + "/")

            badge = await p.js("document.querySelector('.nav .badge')?.innerText ?? null")
            unrated = await p.js("fetch('/api/moments/summary').then(r => r.json()).then(s => s.unrated)")
            check(f"contador no menu (por avaliar = {unrated}, mostra {badge})",
                  badge == str(unrated) if unrated else badge is None)

            rating_select = "[...document.querySelectorAll('main select')].find(s => s.querySelector('option[value=unrated]'))"

            async def show_all_moments():  # the page opens on "Por avaliar", which may be empty
                await p.js(f"(() => {{ const s = {rating_select}; s.value = ''; s.dispatchEvent(new Event('change')); }})()")
                await asyncio.sleep(1.2)

            await p.goto(BASE + "/momentos", wait=3)
            to_rate = await p.js("fetch('/api/moments/summary').then(r => r.json()).then(s => s.unrated)")
            check(f"Momentos abre em 'Por avaliar' (ou em 'Todas' quando não há nada por avaliar: {to_rate})",
                  await p.js(f"{rating_select}.value") == ("unrated" if to_rate else ""))
            check("Momentos: filtro de tema/jogo", await p.js("[...document.querySelectorAll('main .field span')].some(s => s.innerText.includes('Tema'))"))
            await show_all_moments()
            rows = await p.js("document.querySelectorAll('main tbody tr').length")
            check(f"lista de momentos ({rows} linhas)", rows and rows > 0)
            check("hora relativa ('há …' / 'agora' / 'ontem')", await p.js("/há |agora|ontem|anteontem/.test(document.querySelector('main tbody').innerText)"))
            check("Momentos: vídeo apagado aparece como selo curto, sem o texto longo",
                  await p.js("![...document.querySelectorAll('main .m-error')].some(e => e.innerText.startsWith('Vídeo apagado'))"))
            await p.shot("2-momentos.png")

            async def open_first():
                # moments past the retention limit have no video (no "Ver"): then nothing opens
                if not await p.js("[...document.querySelectorAll('main tbody button')].some(b => b.innerText.includes('Ver'))"):
                    return False
                await p.js("[...document.querySelectorAll('main tbody button')].find(b => b.innerText.includes('Ver')).click()")
                await asyncio.sleep(1.5)
                return await p.js("document.querySelector('dialog.player').open")

            if not await open_first():
                print("SKIP janela do vídeo dos momentos: nenhum momento na lista ainda tem vídeo")
            else:
                check("Ver abre a janela do vídeo", True)
                check("a janela tem o vídeo", await p.js("!!document.querySelector('dialog.player video')"))
                await p.shot("3-janela-video.png")

                await p.key("Escape", "Escape", 27)
                await asyncio.sleep(0.6)
                check("Esc fecha a janela", not await p.js("document.querySelector('dialog.player').open"))
                check("vídeo removido ao fechar (parou de tocar)", not await p.js("!!document.querySelector('dialog.player video')"))

                await open_first()
                await p.js("[...document.querySelectorAll('dialog.player button')].find(b => b.innerText.includes('Fechar')).click()")
                await asyncio.sleep(0.6)
                check("botão ✕ Fechar fecha a janela", not await p.js("document.querySelector('dialog.player').open"))

                await open_first()
                await p.click_at(8, 8)  # backdrop corner
                await asyncio.sleep(0.6)
                check("clique fora da janela fecha-a", not await p.js("document.querySelector('dialog.player').open"))

                await open_first()
                await p.click_at(700, 500)  # inside the video area
                await asyncio.sleep(0.6)
                check("clique dentro da janela NÃO a fecha", await p.js("document.querySelector('dialog.player').open"))
                await p.key("Escape", "Escape", 27)
                await asyncio.sleep(0.5)

                await open_first()
                await p.js("[...document.querySelectorAll('dialog.player button')].find(b => b.innerText.includes('pico')).click()")
                await asyncio.sleep(1.5)
                t = await p.js("document.querySelector('dialog.player video').currentTime")
                check(f"'Ir para o pico' salta para ~35 s (está em {t:.1f} s)", t is not None and 33 <= t <= 40)
                await p.key("Escape", "Escape", 27)
                await asyncio.sleep(0.5)

            # sort by score from the column header, remembered after a reload
            scores = "[...document.querySelectorAll('main tbody .m-score b')].map(b => parseInt(b.innerText))"
            await p.js("[...document.querySelectorAll('main thead button')].find(b => b.innerText.includes('Pontuação')).click()")
            await asyncio.sleep(1.2)
            values = await p.js(scores)
            check("Momentos: clicar em Pontuação ordena do maior para o menor", values == sorted(values, reverse=True))
            await p.goto(BASE + "/momentos")
            check("Momentos: ordenação lembrada depois de recarregar",
                  await p.js("document.querySelector('main thead th[aria-sort]').innerText.includes('Pontuação')"))
            await show_all_moments()
            await p.js("[...document.querySelectorAll('main thead button')].find(b => b.innerText.includes('Quando')).click()")
            await asyncio.sleep(1.2)

            # ← Anterior: back to the moment watched before (no rating is changed)
            await open_first()
            src = "document.querySelector('dialog.player video')?.getAttribute('src')"
            first = await p.js(src)
            await p.key("n", "KeyN", 78)
            await asyncio.sleep(1.2)
            second = await p.js(src)
            if second and second != first:
                await p.key("ArrowLeft", "ArrowLeft", 37)
                await asyncio.sleep(1.2)
                check("← Anterior volta ao momento visto antes", await p.js(src) == first)
            await p.key("Escape", "Escape", 27)
            await asyncio.sleep(0.5)

            # live update: a moment created while the page is open must appear on its own
            before = await p.js("document.querySelectorAll('main tbody tr').length")
            subprocess.run(["docker", "compose", "exec", "-T", "detector", "python", "-c", INSERT_TEST_MOMENT],
                           cwd=str(pathlib.Path(__file__).resolve().parent.parent), check=True, capture_output=True)
            await asyncio.sleep(4)
            after = await p.js("document.querySelectorAll('main tbody tr').length")
            fresh = await p.js("document.querySelector('main tbody tr.fresh')?.innerText.includes('Novo') ?? false")
            # the list shows at most 100 rows: when full, the new one takes the place of the oldest
            check(f"momento novo aparece sozinho, sem refresh ({before} → {after} linhas)",
                  after == before + 1 or (before == after == 100 and fresh))
            check("momento novo marcado 'Novo'", fresh)
            await p.shot("5-novo-momento.png")
            subprocess.run(["docker", "compose", "exec", "-T", "detector", "python", "-c", DELETE_TEST_MOMENT],
                           cwd=str(pathlib.Path(__file__).resolve().parent.parent), check=True, capture_output=True)

            # keyboard shortcuts: only ever on a temporary moment, so real ratings are never touched
            repo = str(pathlib.Path(__file__).resolve().parent.parent)
            made = subprocess.run(["docker", "compose", "exec", "-T", "detector", "python", "-c", INSERT_SHORTCUT_MOMENT],
                                  cwd=repo, check=True, capture_output=True, text=True).stdout.strip().splitlines()
            target = made[-1] if made and made[-1] != "none" else None
            if target:
                try:
                    await p.goto(BASE + "/momentos")
                    check("dicas de atalhos visíveis na página", await p.js("document.body.innerText.includes('ir para o pico')"))
                    await open_first()
                    on_target = await p.js("document.querySelector('dialog.player video')?.getAttribute('src') ?? ''")
                    on_target = target in on_target
                    if on_target:  # another moment may have arrived first: then no key is pressed
                        await p.key("b", "KeyB", 66)
                        await asyncio.sleep(1.5)
                    rating = await p.js(f"""fetch('/api/moments?limit=200').then(r => r.json())
                      .then(ms => ms.find(m => m.id === '{target}')?.rating ?? null)""")
                    check("atalho B avalia o momento aberto como bom", on_target and rating == "good")
                    await p.key("Escape", "Escape", 27)
                    await asyncio.sleep(0.5)
                    await show_all_moments()  # the temporary moment is rated now: not in "Por avaliar"
                    await open_first()
                    on_target = target in (await p.js("document.querySelector('dialog.player video')?.getAttribute('src') ?? ''"))
                    if on_target:  # 👎 then key 1: the reason goes to the temporary moment, never to the next one
                        await p.key("m", "KeyM", 77)
                        await asyncio.sleep(1.5)
                        asked = await p.js("document.querySelector('.reason-ask')?.innerText ?? ''")
                        await p.key("1", "Digit1", 49)
                        await asyncio.sleep(1.2)
                        reason = await p.js(f"""fetch('/api/moments?limit=200').then(r => r.json())
                          .then(ms => ms.find(m => m.id === '{target}')?.rating_reason ?? null)""")
                    check(f"👎 pergunta o motivo e a tecla 1 guarda-o ({reason if on_target else 'não aberto'})",
                          on_target and bool(asked) and reason == "nothing")
                    await p.key("Escape", "Escape", 27)
                    await asyncio.sleep(0.5)
                finally:
                    subprocess.run(["docker", "compose", "exec", "-T", "detector", "python", "-c", DELETE_TEST_MOMENT],
                                   cwd=repo, check=True, capture_output=True)

            # Clips: only looks. Never generates, approves, rejects or deletes anything.
            await p.goto(BASE + "/momentos?avaliacao=good")
            if await p.js("document.querySelectorAll('main tbody .m-rate').length") > 0:
                check("Momentos bons: cada um tem o botão ou o estado do clip",
                      await p.js("[...document.querySelectorAll('main tbody tr')].every(r => !r.querySelector('button[aria-pressed=true]') || r.querySelector('.m-clip') || r.innerText.includes('—') || r.innerText.includes('Sem vídeo'))"))
            gen = "[...document.querySelectorAll('main tbody button')].find(b => b.innerText.includes('Gerar clip'))"
            if await p.js(f"!!{gen}"):  # opens the format window only: nothing is requested
                await p.js(f"{gen}.click()")
                await asyncio.sleep(1.5)
                check("Gerar clip: janela de formato com os 4 formatos",
                      await p.js("document.querySelectorAll('dialog.format-picker .format-choice').length === 4"))
                check("Gerar clip: Split Screen em primeiro e interruptor 'Cortar em frases completas'",
                      await p.js("document.querySelector('dialog.format-picker .format-choice').innerText.includes('Split Screen')")
                      and await p.js("document.querySelector('dialog.format-picker').innerText.includes('Cortar em frases completas')"))
                t0 = await p.js(live_time(".format-preview"))
                await asyncio.sleep(1)
                check("Gerar clip: pré-visualização em vídeo a tocar",
                      await p.js(live_drawn(".format-preview")) and await p.js(live_time(".format-preview")) > t0 >= 0)
                await p.js("document.querySelector('.format-preview .live-preview-play').click()")  # pause
                await asyncio.sleep(0.3)
                before = await p.js(live_hash(".format-preview"))
                other = "[...document.querySelectorAll('.format-choice')].find(b => b.getAttribute('aria-checked') !== 'true')"
                await p.js(f"{other}.click()")  # draft only: the format is remembered only when a clip is requested
                await asyncio.sleep(0.4)
                check("Gerar clip: mudar o formato muda a pré-visualização logo",
                      await p.js(live_hash(".format-preview")) != before)
                await p.js("[...document.querySelectorAll('.format-choice')].find(b => b.innerText.includes('Gameplay')).click()")
                for _ in range(20):  # waits for the facecam box (streamer default or detection)
                    if not await p.js("document.querySelector('dialog.format-picker').innerText.includes('A procurar a facecam')"):
                        break
                    await asyncio.sleep(0.5)
                await asyncio.sleep(0.3)
                has_cam = not await p.js("!!document.querySelector('dialog.format-picker .cam-missing')")
                before = await p.js(live_hash(".format-preview"))
                await p.js("[...document.querySelectorAll('dialog.format-picker .corner-picks button')].find(b => b.getAttribute('aria-checked') !== 'true').click()")
                await asyncio.sleep(0.4)
                moved = await p.js(live_hash(".format-preview")) != before
                check(f"Gerar clip: Gameplay Focus com canto da facecam ({'facecam encontrada' if has_cam else 'sem facecam: aviso'})",
                      await p.js("document.querySelectorAll('dialog.format-picker .corner-picks button').length === 4")
                      and (moved if has_cam else True))
                await p.shot("8c-gameplay.png")
                await p.shot("8b-formato.png")
                await p.js("document.querySelector('dialog.format-picker').close()")
            check("menu tem 'Clips'", await p.js("[...document.querySelectorAll('nav a')].some(a => a.innerText.trim() === 'Clips')"))
            await p.goto(BASE + "/clips")
            check("Clips: filtros e colunas", await p.js("document.querySelectorAll('main .field').length === 6 && document.querySelector('main thead').innerText.includes('Rever') && document.querySelector('main thead').innerText.includes('Enviado para')"))
            await p.shot("8-clips.png")
            if await p.js("[...document.querySelectorAll('main tbody button')].some(b => b.innerText.includes('Ver'))"):
                await p.js("[...document.querySelectorAll('main tbody button')].find(b => b.innerText.includes('Ver')).click()")
                await asyncio.sleep(2)
                size = await p.js("(() => { const v = document.querySelector('dialog.player video'); return v && [v.videoWidth, v.videoHeight]; })()")
                check(f"Clips: vídeo vertical a tocar ({size})", size == [1080, 1920])
                box = await p.js("(() => { const r = document.querySelector('dialog.player video').getBoundingClientRect(); return r.height > r.width; })()")
                check("Clips: pré-visualização em formato vertical", box)
                check("Clips: formato e legendas no editor", await p.js("document.querySelectorAll('.format-tabs button').length === 4 && !!document.querySelector('.format-switch input')"))
                check("Clips: campo do título do vídeo", await p.js("document.querySelector('.clip-texts').innerText.includes('Título no topo')"))
                # Publishing (M8): only looked at, never sent.
                check("Clips: secção 'Publicar no YouTube' no editor",
                      await p.js("[...document.querySelectorAll('.studio-more summary')].some(s => s.innerText.includes('Publicar no YouTube'))"))
                if await p.js("['Aprovado', 'Enviado'].includes(document.querySelector('.studio-head .pill').innerText.trim())"):
                    for _ in range(10):
                        if await p.js("!!document.querySelector('.publish-form select') || document.querySelector('.publish-panel').innerText.includes('Nenhum canal')"):
                            break
                        await asyncio.sleep(0.3)
                    check("Clips: publicar mostra os canais e não deixa escolher Público",
                          await p.js("document.querySelector('.publish-panel').innerText.includes('Nenhum canal') || "
                                     "(![...document.querySelectorAll('.publish-form option')].some(o => o.innerText.startsWith('Público') && !o.disabled) "
                                     "&& [...document.querySelectorAll('.publish-form select')].filter(x => x.querySelector('option[value=private]'))"
                                     ".every(x => x.value === 'private'))"))
                    await p.js("document.querySelector('.publish-panel').scrollIntoView({block: 'start'})")
                    await p.shot("9p-publicar.png")
                # U3: the publish section is open only while the clip is approved and not sent yet
                check("Clips: secção de publicação aberta só em 'Aprovado'",
                      await p.js("(() => { const d = document.querySelector('.publish-panel'); if (!d) return true;"
                                 " return d.open === (document.querySelector('.studio-head .pill').innerText.trim() === 'Aprovado'); })()"))
                # U2: subtitles off hide the subtitle editing (draft only: switched back at once)
                switch = "document.querySelector('.format-switch input')"
                if await p.js(f"{switch}.checked"):
                    await p.js(f"{switch}.click()")
                    await asyncio.sleep(0.4)
                    check("Clips: legendas desligadas escondem a lista e os estilos",
                          await p.js("!document.querySelector('.cue-list') && !document.querySelector('.sub-styles') && !!document.querySelector('.subs-off')"))
                    await p.shot("9s-legendas-desligadas.png")
                    await p.js(f"{switch}.click()")
                    await asyncio.sleep(0.4)
                    check("Clips: ligar de novo repõe as legendas (sem alterações por guardar)",
                          await p.js("!!document.querySelector('.cue-list') && !document.querySelector('.studio-foot').innerText.includes('por guardar')"))
                await p.shot("9-clip-video.png")
                if await p.js("document.querySelectorAll('.cue-list .cue').length") > 0:
                    await p.js("document.querySelectorAll('.cue-list .cue-at')[2].click()")
                    await asyncio.sleep(0.4)
                    check("Clips: escolher uma legenda mostra os tempos só dessa",
                          await p.js("document.querySelectorAll('.cue-times').length === 1 && document.querySelectorAll('.timeline-cue.selected').length === 1"))
                    check("Clips: editor cabe no ecrã sem deslizar a janela",
                          await p.js("(() => { const d = document.querySelector('dialog.player'); return d.scrollHeight <= d.clientHeight + 1 && document.querySelector('.studio-foot').getBoundingClientRect().bottom <= innerHeight; })()"))
                    await p.js("document.querySelector('.word-chip').click()")
                    await asyncio.sleep(0.2)
                    check("Clips: palavra escolhida mostra cor, negrito e tamanho (sem guardar)",
                          await p.js("document.querySelectorAll('.word-tools .swatch').length === 6 && document.querySelector('.word-tools').innerText.includes('Negrito')"))
                    await p.shot("9b-clip-editor.png")
                await p.js("[...document.querySelectorAll('.studio-more summary')].find(s => /Fundo|Tamanho e parte|Imagem e janela|Divisão/.test(s.innerText)).click()")
                await asyncio.sleep(1.5)
                big = "document.querySelector('dialog.player video.clip-video')"
                await p.js(f"(() => {{ const v = {big}; v.pause(); v.currentTime = 5; }})()")
                await asyncio.sleep(1.5)
                at = await p.js(live_time(".bg-preview"))
                offset = await p.js("+(document.querySelector('.bg-preview').dataset.offset || 0)")  # clip cut (M10)
                check(f"Clips: pré-visualização no mesmo instante do vídeo grande, em pausa ({at:.2f} s)",
                      await p.js(live_drawn(".bg-preview")) and abs(at - 5 - offset) < 0.05)
                await p.js(f"(() => {{ const v = {big}; v.muted = true; return v.play(); }})()")  # muted: no click in headless
                await asyncio.sleep(1.5)
                gap = await p.js(f"Math.abs({big}.currentTime + {offset} - document.querySelector('.bg-preview video').currentTime)")
                check(f"Clips: pré-visualização toca com o vídeo grande (diferença {gap:.2f} s)",
                      await p.js(live_time(".bg-preview")) > 5.5 + offset and gap < 0.3)
                await p.js(f"{big}.pause()")
                # start and end (M10): draft only, never saved
                cut_panel = "document.querySelector('.cut-tune')"
                check("Clips: painel Início e fim aberto, com início, fim, duração e 'Cortar em frases completas'",
                      await p.js("document.querySelector('details.cut-panel').open")
                      and await p.js(f"{cut_panel}.querySelectorAll('input[type=range]').length === 2 && {cut_panel}.innerText.includes('Fica com')")
                      and await p.js(f"{cut_panel}.innerText.includes('Cortar em frases completas')"))
                await p.js(f"(() => {{ const r = {cut_panel}.querySelector('input[aria-label=\"Início do clip\"]'); r.value = 3; r.dispatchEvent(new Event('input')); }})()")
                await asyncio.sleep(0.3)
                check("Clips: mexer no início marca o corte como ajustado à mão (sem guardar)",
                      await p.js("[...document.querySelectorAll('.studio-more summary')].some(s => s.innerText.includes('ajustado à mão'))")
                      and await p.js(f"{cut_panel}.innerText.includes('Desfazer o corte à mão')"))
                await p.shot("9g-inicio-fim.png")
                title_slider = "document.querySelector('.bg-controls input[aria-label=\"Altura do título no vídeo\"]')"
                if not await p.js(f"!!{title_slider}"):  # a title in the draft only, so the slider shows
                    await p.js("(() => { const i = document.querySelector('.studio-title input'); i.value = 'Teste do título'; i.dispatchEvent(new Event('input')); })()")
                    await asyncio.sleep(0.4)
                if await p.js(f"!!{title_slider}"):  # draft only: never saved
                    before = await p.js(live_hash(".bg-preview"))
                    await p.js(f"(() => {{ const r = {title_slider}; r.value = 0.5; r.dispatchEvent(new Event('input')); }})()")
                    await asyncio.sleep(0.4)
                    check("Clips: mudar a altura do título mexe-o na pré-visualização",
                          await p.js(live_hash(".bg-preview")) != before)
                    await p.shot("9h-titulo-altura.png")
                slider = "document.querySelector('.bg-controls input[aria-label=\"Altura das legendas no vídeo\"]')"
                if await p.js(f"!!{slider}"):  # draft only: never saved
                    before = await p.js(live_hash(".bg-preview"))
                    await p.js(f"(() => {{ const r = {slider}; r.value = 0.3; r.dispatchEvent(new Event('input')); }})()")
                    await asyncio.sleep(0.4)
                    check("Clips: mudar a altura das legendas mexe-as na pré-visualização",
                          await p.js(live_hash(".bg-preview")) != before
                          and await p.js("document.querySelector('.bg-controls').innerText.includes('Voltar à automática')"))
                    await p.shot("9e-legendas-altura.png")
                    check("Clips: 4 estilos de legenda", await p.js("document.querySelectorAll('.sub-styles button').length === 4"))
                    before = await p.js(live_hash(".bg-preview"))
                    await p.js("[...document.querySelectorAll('.sub-styles button')].find(b => b.innerText.includes('Caixa')).click()")
                    await asyncio.sleep(0.4)
                    styled = await p.js(live_hash(".bg-preview")) != before
                    colored = "document.querySelectorAll('.cue-list .cue').length"
                    await p.js("[...document.querySelectorAll('.cue-head-actions button')].find(b => b.innerText.includes('Destacar')).click()")
                    await asyncio.sleep(1.5)  # draft only: nothing is saved
                    check("Clips: estilo muda a pré-visualização e 'Destacar palavras' responde",
                          styled and await p.js("document.querySelector('.studio-foot').innerText.includes('por guardar')"))
                    await p.shot("9f-estilo-destaque.png")
                    await p.js("[...document.querySelectorAll('.bg-controls button')].find(b => b.innerText.includes('Voltar à automática')).click()")
                await p.shot("9d-clip-fundo.png")
                await p.js("[...document.querySelectorAll('.studio-more summary')].find(s => /Fundo|Tamanho e parte|Imagem e janela|Divisão/.test(s.innerText)).click()")
                # Facecam: opening it only looks (a detection result may be kept as a cache in the clip).
                await p.js("[...document.querySelectorAll('.studio-more summary')].find(s => s.innerText.startsWith('Facecam')).click()")
                for _ in range(20):
                    if await p.js("document.querySelector('.cam-frame')?.naturalHeight > 0"):
                        break
                    await asyncio.sleep(0.5)
                check("Clips: facecam com a imagem original e o retângulo (ou opção de o desenhar)",
                      await p.js("document.querySelector('.cam-frame')?.naturalHeight > 0 && (!!document.querySelector('.cam-box') || [...document.querySelectorAll('.cam-actions button')].some(b => b.innerText.includes('Desenhar')))"))
                await p.js("document.querySelector('.cam-actions').scrollIntoView({block: 'end'})")
                await asyncio.sleep(0.3)
                check("Clips: painel da facecam não passa por cima dos botões de baixo",
                      await p.js("document.querySelector('.cam-actions').getBoundingClientRect().bottom <= document.querySelector('.timeline, .studio-foot').getBoundingClientRect().top + 1"))
                await p.shot("9e-clip-facecam.png")
                box = await p.js("(() => { const r = document.querySelector('.cam-box')?.getBoundingClientRect(); return r ? [r.left, r.top, r.width, r.height] : null; })()")
                if box:  # drag it with the mouse: only the draft changes, nothing is saved
                    x, y = box[0] + box[2] / 2, box[1] + box[3] / 2
                    for kind, px, py in (("mousePressed", x, y), ("mouseMoved", x - 40, y + 30), ("mouseMoved", x - 80, y + 60),
                                         ("mouseReleased", x - 80, y + 60)):
                        await p.send("Input.dispatchMouseEvent", type=kind, x=px, y=py, button="left", buttons=1, clickCount=1)
                    await asyncio.sleep(0.3)
                    moved = await p.js("document.querySelector('.cam-box').getBoundingClientRect().left")
                    check("Clips: arrastar o retângulo da facecam muda o corte (sem guardar)",
                          moved < box[0] - 30 and await p.js("[...document.querySelectorAll('.cam-actions button')].find(b => b.innerText.includes('Guardar este corte')).disabled === false"))
                await p.js("[...document.querySelectorAll('.studio-more summary')].find(s => s.innerText.startsWith('Facecam')).click()")
                # The save button, with every request blocked in the page: nothing reaches the real clip.
                edit = await p.js("""(() => {
                  const rows = () => document.querySelectorAll('.cue-list .cue').length;
                  const buttons = () => [...document.querySelectorAll('dialog.player button')];
                  const before = rows();
                  buttons().find(b => b.innerText.includes('Adicionar no tempo')).click();
                  return new Promise(ok => setTimeout(() => {
                    const added = rows() === before + 1 && document.querySelectorAll('.cue.selected .cue-times input[type=number]').length === 2;
                    const row = [...document.querySelectorAll('.cue-list .cue')].find(r => r.querySelector('.cue-text input').value === '');
                    row.querySelector('button[aria-label="Remover legenda"]').click();
                    setTimeout(() => ok(added && rows() === before), 100);
                  }, 100));
                })()""")
                check("Clips: adicionar e remover legendas (só no rascunho)", edit)
                sent = await p.js("""(() => {
                  window.__sent = [];
                  window.confirm = () => true;
                  XMLHttpRequest.prototype.open = function (m, u) { this.__m = m; this.__u = u; };
                  XMLHttpRequest.prototype.setRequestHeader = function () {};
                  XMLHttpRequest.prototype.send = function (b) { window.__sent.push([this.__m, this.__u, b]); };
                  window.fetch = (u, o) => { window.__sent.push([o?.method || 'GET', String(u?.url || u), o?.body]); return new Promise(() => {}); };
                  [...document.querySelectorAll('dialog.player button')].find(b => b.innerText.includes('Guardar e gerar')).click();
                  return window.__sent.filter(r => r[0] === 'PATCH').map(r => String(r[2]));
                })()""")
                check("Clips: guardar envia título e legendas", len(sent) == 1 and '"title"' in sent[0])
                await p.key("Escape", "Escape", 27)
                await asyncio.sleep(0.3)
                check("Clips: Esc fecha e liberta o vídeo",
                      await p.js("!document.querySelector('dialog.player').open && !document.querySelector('dialog.player video')"))

            await p.goto(BASE + "/definicoes")
            check("Definições: limiar e pesos editáveis",
                  await p.js("document.querySelectorAll('main input[type=range]').length") == 5)
            await asyncio.sleep(1.5)
            check("Definições: mostra o que os valores fariam aos momentos avaliados (sem guardar)",
                  await p.js("document.querySelector('.eval-card')?.innerText.includes('Bons que ficavam') ?? false"))
            await p.shot("6-definicoes.png")

            await p.goto(BASE + "/streamers")
            check("Streamers: colunas 'Agora' e 'Momentos detetados'",
                  await p.js("['Agora', 'Momentos detetados'].every(t => document.querySelector('main thead').innerText.includes(t))"))
            if await p.js("document.querySelectorAll('main .pill.live').length") > 0:
                check("Streamers: espectadores junto ao 'Em direto' ('… a ver')",
                      await p.js("!!document.querySelector('main .viewers')?.innerText.includes('a ver')"))
            check("Streamers: interruptor geral das gravações (só olha)",
                  await p.js("!!document.querySelector('.pause-bar input[role=switch]')"))
            check("Streamers: diz quantos têm a gravação ligada (ou avisa que nenhum tem)",
                  await p.js("/com gravação ligada|Nenhum streamer tem|em pausa/.test(document.querySelector('.pause-bar').innerText)"))
            await p.shot("7-streamers.png")

            await p.goto(BASE + "/temas")
            check("menu tem 'Temas e jogos'", await p.js("[...document.querySelectorAll('nav a')].some(a => a.innerText.includes('Temas'))"))
            check("Temas: populares reais da Twitch", await p.js("document.querySelectorAll('.popular button').length") > 0)
            followed = "fetch('/api/topics').then(r => r.json()).then(ts => ts.filter(t => t.name === 'Grand Theft Auto VI').length)"
            before_topics = await p.js(followed)  # only this topic: someone may be using the app meanwhile
            await p.js("""(() => { const i = document.querySelector('main input[role=combobox]'); i.focus();
              i.value = 'Grand Theft Auto VI'; i.dispatchEvent(new Event('input', {bubbles: true})); })()""")
            await asyncio.sleep(2)
            first_cat = await p.js("document.querySelector('.combo-list .cat-name')?.innerText ?? null")
            check(f"Temas: sugestões ao escrever, nome exato primeiro ({first_cat})", first_cat == "Grand Theft Auto VI")
            await p.key("ArrowDown", "ArrowDown", 40)
            await asyncio.sleep(0.2)
            check("Temas: setas escolhem a sugestão", await p.js("document.querySelector('.combo-list li.active .cat-name')?.innerText ?? null") == first_cat)
            await p.shot("8-temas.png")
            await p.key("Escape", "Escape", 27)
            await asyncio.sleep(0.2)
            check("Temas: Esc fecha as sugestões sem seguir nada",
                  not await p.js("!!document.querySelector('.combo-list')")
                  and await p.js(followed) == before_topics)

            await p.goto(BASE + "/diretos")
            link = await p.js("[...document.querySelectorAll('main tbody a')].find(a => a.innerText.includes('momento'))?.getAttribute('href') ?? null")
            check(f"Diretos: ligação para os momentos do direto ({link})", link and "livestream=" in link)
            if link:
                await p.goto(BASE + link, wait=3)
                check("Momentos filtrados por direto", await p.js("document.body.innerText.includes('Só os momentos de um direto')"))

            alerts = await p.js("fetch('/api/system/alerts').then(r => r.json())")
            shown = await p.js("document.querySelectorAll('.alerts .alert').length")
            check(f"aviso no topo coerente com a API ({len(alerts)} avisos, {shown} mostrados)", len(alerts) == shown)

            # opening and closing many videos must not starve the page of connections
            await p.goto(BASE + "/momentos", wait=3)
            await show_all_moments()
            for _ in range(8):
                if not await open_first():  # no moment with video left (retention)
                    break
                await p.key("Escape", "Escape", 27)
                await asyncio.sleep(0.3)
            t0 = time.time()
            ok = await p.js("""Promise.race([fetch('/api/moments/summary').then(r => r.ok),
              new Promise(r => setTimeout(() => r(false), 5000))])""")
            check(f"API continua a responder depois de abrir/fechar 8 vídeos ({time.time() - t0:.1f} s)", ok)

            await p.send("Emulation.setDeviceMetricsOverride", width=390, height=844, deviceScaleFactor=2, mobile=True)
            await p.goto(BASE + "/momentos", wait=2.5)
            await show_all_moments()
            overflow = await p.js("document.documentElement.scrollWidth > window.innerWidth + 1")
            visible = None
            for _ in range(12):
                visible = await p.js("""(() => { const b = [...document.querySelectorAll('main tbody button')].find(b => b.innerText.includes('Ver'));
                  if (!b) return null; const r = b.getBoundingClientRect(); return r.right <= window.innerWidth && r.left >= 0; })()""")
                if visible is not None:
                    break
                await asyncio.sleep(0.5)
            if visible is None:
                print("    (página:", await p.js("location.href + ' | linhas: ' + document.querySelectorAll('main tbody tr').length + ' | ' + document.querySelector('main').innerText.slice(0, 200)"), ")")
            check("telemóvel: botão Ver visível sem deslizar a tabela", visible)
            check("ecrã de telemóvel sem scroll horizontal da página", not overflow)
            await p.shot("4-momentos-telemovel.png")
            await p.goto(BASE + "/clips", wait=2.5)
            if await p.js("[...document.querySelectorAll('main tbody button')].some(b => b.innerText.includes('Ver'))"):
                await p.js("[...document.querySelectorAll('main tbody button')].find(b => b.innerText.includes('Ver')).click()")
                await asyncio.sleep(1.5)
                check("telemóvel: editor do clip sem scroll horizontal",
                      await p.js("(() => { const d = document.querySelector('dialog.player'); return d.scrollWidth <= d.clientWidth + 1; })()"))
                await p.shot("9c-clip-telemovel.png")
    finally:
        chrome.terminate()
    print(f"\n{sum(ok for _, ok in results)}/{len(results)} verificações OK; capturas em {OUT}")


if __name__ == "__main__":
    asyncio.run(main())
