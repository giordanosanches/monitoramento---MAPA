"""
Monitora a página do MAPA (Acompanhamento da Produção Sucroalcooleira)
e envia e-mail quando aparece uma quinzena nova ou uma quinzena é revisada.

Variáveis de ambiente (configuradas como Secrets no GitHub):
  SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, EMAIL_TO
Opcional:
  PAGE_URL      -> troque quando mudar a safra (ex.: .../2027-2028)
  FORCE_EMAIL=1 -> envia e-mail mesmo sem novidade (para teste)
"""
import json
import os
import re
import smtplib
import sys
from email.mime.text import MIMEText
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

PAGE_URL = os.environ.get("PAGE_URL") or (
    "https://www.gov.br/agricultura/pt-br/assuntos/sustentabilidade/agroenergia/"
    "acompanhamento-da-producao-sucroalcooleira/2026-2027"
)
STATE_FILE = Path(__file__).parent / "estado.json"

# "Volumes Acumulados até: 01/11/2026 (atualizado em 12/11/2026)"
ENTRY_RE = re.compile(
    r"Volumes\s+Acumulados\s+at[ée]:?\s*(\d{2}/\d{2}/\d{4})"
    r"\s*\(?\s*atualizado\s+em\s*(\d{2}/\d{2}/\d{4})",
    re.IGNORECASE,
)


def fetch_page(url: str) -> str:
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36",
        "Accept-Language": "pt-BR,pt;q=0.9",
    }
    resp = requests.get(url, headers=headers, timeout=60)
    resp.raise_for_status()
    return resp.text


def parse(html: str, base_url: str) -> dict:
    """Devolve {corte: {"atualizado": data, "links": [urls]}}."""
    soup = BeautifulSoup(html, "html.parser")
    content = soup.find(id="content") or soup  # área principal do Plone/gov.br
    entries = {}

    # Lê a página em ordem: cada "Volumes Acumulados até ..." abre uma
    # quinzena, e os links de PDF/XLS que vêm logo depois pertencem a ela.
    # Funciona tanto com uma quinzena por linha quanto com tudo num bloco só.
    buffer, current = "", None
    for el in content.descendants:
        if getattr(el, "name", None) == "a" and el.get("href"):
            if current and re.search(r"\.(xls|xlsx|pdf)$", el["href"], re.I):
                link = urljoin(base_url, el["href"])
                if link not in entries[current]["links"]:
                    entries[current]["links"].append(link)
        elif isinstance(el, str):
            buffer = " ".join((buffer + " " + el).split())[-300:]
            m = None
            for m in ENTRY_RE.finditer(buffer):
                pass
            if m and m.group(1) != current:
                current = m.group(1)
                entries.setdefault(current, {"atualizado": m.group(2), "links": []})
                entries[current]["atualizado"] = m.group(2)
                buffer = ""

    return entries


def diff(old: dict, new: dict) -> list[str]:
    msgs = []
    for corte, info in new.items():
        if corte not in old:
            msgs.append(f"NOVA quinzena: acumulado até {corte} (publicado em {info['atualizado']})")
        elif old[corte]["atualizado"] != info["atualizado"]:
            msgs.append(
                f"REVISÃO: acumulado até {corte} foi atualizado em {info['atualizado']} "
                f"(antes: {old[corte]['atualizado']})"
            )
    return msgs


def send_email(subject: str, body: str) -> None:
    host = os.environ["SMTP_HOST"]
    port = int(os.environ.get("SMTP_PORT", "465"))
    user = os.environ["SMTP_USER"]
    password = os.environ["SMTP_PASSWORD"]
    to = [e.strip() for e in os.environ["EMAIL_TO"].split(",") if e.strip()]

    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = user
    msg["To"] = ", ".join(to)

    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=60) as s:
            s.login(user, password)
            s.sendmail(user, to, msg.as_string())
    else:  # 587 / STARTTLS
        with smtplib.SMTP(host, port, timeout=60) as s:
            s.starttls()
            s.login(user, password)
            s.sendmail(user, to, msg.as_string())


def main() -> int:
    html = fetch_page(PAGE_URL)
    current = parse(html, PAGE_URL)
    if not current:
        print("ERRO: nenhuma quinzena encontrada na página. O layout pode ter mudado.")
        return 1  # faz o workflow falhar -> o GitHub te avisa por e-mail

    ultima = max(current, key=lambda d: d[6:] + d[3:5] + d[:2])  # dd/mm/aaaa
    print(f"{len(current)} quinzenas encontradas. Última: {ultima}")

    first_run = not STATE_FILE.exists()
    old = {} if first_run else json.loads(STATE_FILE.read_text(encoding="utf-8"))
    changes = [] if first_run else diff(old, current)
    force = os.environ.get("FORCE_EMAIL") == "1"

    if changes or force:
        linhas = changes or ["(e-mail de teste: nenhuma novidade desde a última checagem)"]
        body = "\n".join(linhas)
        body += f"\n\nÚltima quinzena na página: acumulado até {ultima} " \
                f"(atualizado em {current[ultima]['atualizado']})"
        for link in current[ultima]["links"]:
            body += f"\n  {link}"
        body += f"\n\nPágina: {PAGE_URL}\n"
        subject = "[MAPA Sucroalcooleira] " + (
            f"Nova atualização: acumulado até {ultima}" if changes else "Teste do monitor"
        )
        send_email(subject, body)
        print("E-mail enviado:\n" + body)
    else:
        print("Primeira execução: estado salvo, sem e-mail." if first_run else "Sem novidades.")

    STATE_FILE.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
