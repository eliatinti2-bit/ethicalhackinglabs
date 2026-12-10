"""
JARVIS - assistente vocale personale basato su Claude.

Modalità:
    python jarvis.py            -> voce: parli dopo aver premuto Invio
    python jarvis.py --wake     -> voce: resta in ascolto di "Hey Jarvis"
    python jarvis.py --testo    -> solo tastiera e schermo (utile per provarlo)

Credenziali: `ant auth login` oppure la variabile d'ambiente ANTHROPIC_API_KEY.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

import anthropic

# ---------------------------------------------------------------------------
# Configurazione
# ---------------------------------------------------------------------------

MODELLO = "claude-opus-5-5"
EFFORT = "low"                 # "low" = risposte rapide; alza a "medium" se vuoi più ragionamento
CARTELLA_DATI = Path.home() / ".jarvis"
FILE_NOTE = CARTELLA_DATI / "note.json"
MODELLO_WHISPER = "small"      # "base" è più veloce, "medium" più preciso
FREQ = 16000                   # Hz, quella che si aspettano Whisper e openwakeword

# Le app che Jarvis può aprire. Per sicurezza apre SOLO quelle in questa lista:
# aggiungi le tue (nome detto a voce -> comando per Windows / macOS / Linux).
APP = {
    "calcolatrice": {"Windows": "calc", "Darwin": "Calculator", "Linux": "gnome-calculator"},
    "blocco note": {"Windows": "notepad", "Darwin": "TextEdit", "Linux": "gedit"},
    "browser": {"Windows": "msedge", "Darwin": "Safari", "Linux": "firefox"},
    "terminale": {"Windows": "cmd", "Darwin": "Terminal", "Linux": "gnome-terminal"},
    "esplora file": {"Windows": "explorer", "Darwin": "Finder", "Linux": "nautilus"},
    "spotify": {"Windows": "spotify", "Darwin": "Spotify", "Linux": "spotify"},
}

SYSTEM = f"""Sei JARVIS, l'assistente personale dell'utente: brillante, educato, \
con una punta di ironia britannica. Chiami l'utente "signore" (o come preferisce).
Rispondi SEMPRE in italiano.
Le tue risposte vengono lette ad alta voce da una sintesi vocale, quindi:
- frasi brevi e naturali, di solito una o due;
- niente markdown, elenchi puntati, emoji, tabelle o link;
- scrivi i numeri come si pronunciano quando serve chiarezza.
Usa gli strumenti quando servono per rispondere o per agire; non inventare dati \
che uno strumento può darti (ora, meteo, notizie).
App che puoi aprire: {", ".join(APP)}."""


# ---------------------------------------------------------------------------
# Strumenti (funzioni che Claude può chiamare)
# ---------------------------------------------------------------------------

GIORNI = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]


def ora_e_data() -> str:
    adesso = dt.datetime.now()
    return f"{GIORNI[adesso.weekday()]} {adesso:%d/%m/%Y}, ore {adesso:%H:%M}"


def _get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "jarvis-assistant"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)


CODICI_METEO = {
    0: "sereno", 1: "quasi sereno", 2: "parzialmente nuvoloso", 3: "coperto",
    45: "nebbia", 48: "nebbia", 51: "pioviggine", 53: "pioviggine", 55: "pioviggine",
    61: "pioggia debole", 63: "pioggia", 65: "pioggia forte", 71: "neve debole",
    73: "neve", 75: "neve forte", 80: "rovesci", 81: "rovesci", 82: "rovesci forti",
    95: "temporale", 96: "temporale con grandine", 99: "temporale con grandine",
}


def meteo(citta: str) -> str:
    """Meteo da Open-Meteo (gratuito, senza chiave)."""
    geo = _get_json(
        "https://geocoding-api.open-meteo.com/v1/search?"
        + urllib.parse.urlencode({"name": citta, "count": 1, "language": "it"})
    )
    if not geo.get("results"):
        raise ValueError(f"Città '{citta}' non trovata")
    luogo = geo["results"][0]
    dati = _get_json(
        "https://api.open-meteo.com/v1/forecast?"
        + urllib.parse.urlencode({
            "latitude": luogo["latitude"], "longitude": luogo["longitude"],
            "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "timezone": "auto", "forecast_days": 2,
        })
    )
    c, d = dati["current"], dati["daily"]
    return json.dumps({
        "luogo": f"{luogo['name']}, {luogo.get('country', '')}",
        "adesso": {
            "temperatura": c["temperature_2m"],
            "percepita": c["apparent_temperature"],
            "cielo": CODICI_METEO.get(c["weather_code"], "variabile"),
            "vento_kmh": c["wind_speed_10m"],
        },
        "oggi": {"min": d["temperature_2m_min"][0], "max": d["temperature_2m_max"][0],
                 "prob_pioggia": d["precipitation_probability_max"][0]},
        "domani": {"min": d["temperature_2m_min"][1], "max": d["temperature_2m_max"][1],
                   "prob_pioggia": d["precipitation_probability_max"][1]},
    }, ensure_ascii=False)


def apri_sito(url: str) -> str:
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    webbrowser.open(url)
    return f"Aperto {url}"


def apri_app(nome: str) -> str:
    voce = APP.get(nome.lower().strip())
    if not voce:
        raise ValueError(f"App non nella lista consentita. Disponibili: {', '.join(APP)}")
    sistema = platform.system()
    comando = voce.get(sistema)
    if not comando:
        raise ValueError(f"Nessun comando per {nome} su {sistema}")
    if sistema == "Windows":
        subprocess.Popen(["cmd", "/c", "start", "", comando], shell=False)
    elif sistema == "Darwin":
        subprocess.Popen(["open", "-a", comando])
    else:
        if not shutil.which(comando):
            raise ValueError(f"'{comando}' non è installato")
        subprocess.Popen([comando], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return f"{nome} aperto"


def _carica_note() -> list[dict]:
    if FILE_NOTE.exists():
        return json.loads(FILE_NOTE.read_text(encoding="utf-8"))
    return []


def salva_nota(testo: str) -> str:
    CARTELLA_DATI.mkdir(exist_ok=True)
    note = _carica_note()
    note.append({"quando": dt.datetime.now().strftime("%d/%m/%Y %H:%M"), "testo": testo})
    FILE_NOTE.write_text(json.dumps(note, ensure_ascii=False, indent=2), encoding="utf-8")
    return f"Nota salvata (totale: {len(note)})"


def leggi_note() -> str:
    note = _carica_note()
    if not note:
        return "Nessuna nota salvata."
    return json.dumps(note[-20:], ensure_ascii=False)


def cancella_note() -> str:
    if FILE_NOTE.exists():
        FILE_NOTE.unlink()
    return "Note cancellate."


def imposta_timer(minuti: float, messaggio: str) -> str:
    def suona():
        time.sleep(minuti * 60)
        avvisa(f"Signore, promemoria: {messaggio}")

    threading.Thread(target=suona, daemon=True).start()
    scadenza = dt.datetime.now() + dt.timedelta(minutes=minuti)
    return f"Timer impostato per le {scadenza:%H:%M}"


def info_sistema() -> str:
    info = {"sistema": f"{platform.system()} {platform.release()}"}
    try:
        import psutil
        info["cpu_percento"] = psutil.cpu_percent(interval=0.5)
        info["ram_percento"] = psutil.virtual_memory().percent
        info["disco_percento"] = psutil.disk_usage(str(Path.home())).percent
        batt = psutil.sensors_battery()
        if batt:
            info["batteria"] = f"{batt.percent:.0f}%" + (" in carica" if batt.power_plugged else "")
    except ImportError:
        info["nota"] = "installa psutil per CPU, RAM e batteria"
    return json.dumps(info, ensure_ascii=False)


# Nome -> (funzione, descrizione, parametri JSON Schema)
STRUMENTI = {
    "ora_e_data": (ora_e_data, "Restituisce giorno, data e ora attuali.", {}),
    "meteo": (meteo, "Meteo attuale e previsioni per oggi e domani in una città.",
              {"citta": {"type": "string", "description": "Nome della città, es. Milano"}}),
    "apri_sito": (apri_sito, "Apre un sito web nel browser.",
                  {"url": {"type": "string", "description": "Indirizzo, es. youtube.com"}}),
    "apri_app": (apri_app, "Apre un'applicazione dalla lista consentita.",
                 {"nome": {"type": "string", "enum": list(APP)}}),
    "salva_nota": (salva_nota, "Salva una nota o un appunto per l'utente.",
                   {"testo": {"type": "string"}}),
    "leggi_note": (leggi_note, "Legge le note salvate (le ultime 20).", {}),
    "cancella_note": (cancella_note, "Cancella tutte le note. Solo se l'utente lo chiede esplicitamente.", {}),
    "imposta_timer": (imposta_timer, "Imposta un timer o promemoria che avviserà a voce.",
                      {"minuti": {"type": "number", "description": "Tra quanti minuti"},
                       "messaggio": {"type": "string", "description": "Cosa ricordare"}}),
    "info_sistema": (info_sistema, "Stato del computer: CPU, RAM, disco, batteria.", {}),
}

TOOLS = [
    {
        "name": nome,
        "description": descr,
        "input_schema": {"type": "object", "properties": props,
                         "required": list(props), "additionalProperties": False},
        "strict": True,
    }
    for nome, (_, descr, props) in STRUMENTI.items()
]
# Ricerca web eseguita sui server Anthropic (notizie, fatti recenti). Ha un costo a parte.
TOOLS.append({"type": "web_search_20260318", "name": "web_search", "max_uses": 3})


def esegui_strumento(nome: str, argomenti: dict) -> tuple[str, bool]:
    funzione = STRUMENTI[nome][0]
    try:
        return str(funzione(**argomenti)), False
    except Exception as e:  # l'errore torna a Claude, che lo spiega all'utente
        return f"Errore: {e}", True


# ---------------------------------------------------------------------------
# Cervello: dialogo con Claude
# ---------------------------------------------------------------------------

class Cervello:
    def __init__(self):
        self.client = anthropic.Anthropic()
        self.storia: list[dict] = []

    def chiedi(self, testo: str) -> str:
        inizio_turno = len(self.storia)
        self.storia.append({"role": "user", "content": testo})
        try:
            while True:
                r = self.client.beta.messages.create(
                    model=MODELLO,
                    max_tokens=16000,
                    system=SYSTEM,
                    tools=TOOLS,
                    output_config={"effort": EFFORT},
                    # se il modello rifiuta per un falso positivo, l'API riprova su un altro modello
                    betas=["server-side-fallback-2026-07-01"],
                    fallbacks="default",
                    messages=self.storia,
                )
                if r.stop_reason == "refusal":
                    del self.storia[inizio_turno:]
                    return "Mi spiace, signore, non posso aiutarla con questo."

                self.storia.append({"role": "assistant", "content": r.content})

                if r.stop_reason == "pause_turn":   # ricerca web lunga: continua
                    continue
                if r.stop_reason != "tool_use":
                    return "".join(b.text for b in r.content if b.type == "text").strip()

                risultati = []
                for blocco in r.content:
                    if blocco.type == "tool_use":
                        print(f"  [strumento] {blocco.name} {blocco.input}")
                        uscita, errore = esegui_strumento(blocco.name, blocco.input)
                        risultati.append({"type": "tool_result", "tool_use_id": blocco.id,
                                          "content": uscita, "is_error": errore})
                self.storia.append({"role": "user", "content": risultati})
        except anthropic.AuthenticationError:
            del self.storia[inizio_turno:]
            return "Non riesco ad autenticarmi. Esegua ant auth login o imposti la chiave API."
        except anthropic.RateLimitError:
            del self.storia[inizio_turno:]
            return "Troppe richieste, signore. Riprovi tra poco."
        except anthropic.APIConnectionError:
            del self.storia[inizio_turno:]
            return "Non riesco a collegarmi a internet."
        except anthropic.APIStatusError as e:
            del self.storia[inizio_turno:]
            print(f"  [errore API] {e.status_code}: {e.message}")
            return "Si è verificato un errore con i miei sistemi."


# ---------------------------------------------------------------------------
# Voce: sintesi (parlare) e riconoscimento (ascoltare)
# ---------------------------------------------------------------------------

_tts_lock = threading.Lock()
_tts = None
VOCE_ATTIVA = False


def _pulisci_per_voce(testo: str) -> str:
    testo = re.sub(r"[*_#`>|]", "", testo)
    testo = re.sub(r"https?://\S+", "", testo)
    return testo


def parla(testo: str):
    global _tts
    with _tts_lock:
        if _tts is None:
            import pyttsx3
            _tts = pyttsx3.init()
            for v in _tts.getProperty("voices"):
                ident = f"{v.id} {v.name} {getattr(v, 'languages', '')}".lower()
                if "ital" in ident or "it_it" in ident or "it-it" in ident:
                    _tts.setProperty("voice", v.id)
                    break
            _tts.setProperty("rate", 185)
        _tts.say(_pulisci_per_voce(testo))
        _tts.runAndWait()


def avvisa(testo: str):
    """Usato dai timer: stampa sempre, parla se la voce è attiva."""
    print(f"\nJarvis: {testo}")
    if VOCE_ATTIVA:
        parla(testo)


class Orecchio:
    def __init__(self):
        import numpy as np
        import sounddevice as sd
        from faster_whisper import WhisperModel

        self.np, self.sd = np, sd
        print(f"Carico il modello vocale Whisper '{MODELLO_WHISPER}' (la prima volta lo scarica)...")
        self.whisper = WhisperModel(MODELLO_WHISPER, device="auto", compute_type="int8")

    def registra(self, soglia: float = 0.015, silenzio_fine: float = 1.2,
                 massimo: float = 20.0, attesa_max: float = 8.0):
        """Registra finché parli; si ferma dopo `silenzio_fine` secondi di silenzio."""
        np = self.np
        blocco = int(FREQ * 0.1)
        pezzi, iniziato, silenzio, attesa = [], False, 0.0, 0.0
        with self.sd.InputStream(samplerate=FREQ, channels=1, dtype="float32") as stream:
            while True:
                dati, _ = stream.read(blocco)
                dati = dati[:, 0]
                volume = float(np.sqrt(np.mean(dati ** 2)))
                if volume > soglia:
                    iniziato, silenzio = True, 0.0
                elif iniziato:
                    silenzio += 0.1
                else:
                    attesa += 0.1
                    if attesa > attesa_max:
                        return None
                if iniziato:
                    pezzi.append(dati.copy())
                    if silenzio >= silenzio_fine or len(pezzi) * 0.1 >= massimo:
                        break
        return np.concatenate(pezzi)

    def ascolta(self) -> str:
        audio = self.registra()
        if audio is None:
            return ""
        segmenti, _ = self.whisper.transcribe(audio, language="it", vad_filter=True)
        return " ".join(s.text for s in segmenti).strip()


class ParolaAttivazione:
    """Rileva "Hey Jarvis" con openwakeword (modello già pronto e gratuito)."""

    def __init__(self, sensibilita: float = 0.5):
        import numpy as np
        import openwakeword
        from openwakeword.model import Model

        openwakeword.utils.download_models(["hey_jarvis"])
        self.np = np
        self.modello = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
        self.sensibilita = sensibilita

    def aspetta(self, sd):
        np = self.np
        self.modello.reset()
        with sd.InputStream(samplerate=FREQ, channels=1, dtype="int16") as stream:
            while True:
                dati, _ = stream.read(1280)       # 80 ms
                punteggi = self.modello.predict(np.asarray(dati[:, 0]))
                if max(punteggi.values()) >= self.sensibilita:
                    return


# ---------------------------------------------------------------------------
# Avvio
# ---------------------------------------------------------------------------

USCITA = {"esci", "stop", "basta così", "spegniti", "arrivederci", "chiudi"}


def e_uscita(testo: str) -> bool:
    return testo.lower().strip(" .!?") in USCITA


def modalita_testo(cervello: Cervello):
    print("JARVIS (modalità testo). Scrivi 'esci' per uscire.\n")
    while True:
        try:
            testo = input("Tu: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not testo:
            continue
        if e_uscita(testo):
            break
        print(f"Jarvis: {cervello.chiedi(testo)}\n")


def modalita_voce(cervello: Cervello, wake: bool):
    global VOCE_ATTIVA
    VOCE_ATTIVA = True
    orecchio = Orecchio()
    attivazione = ParolaAttivazione() if wake else None

    parla("Buongiorno signore. Sistemi online.")
    while True:
        try:
            if attivazione:
                print("\n(In ascolto di 'Hey Jarvis'...)")
                attivazione.aspetta(orecchio.sd)
                parla("Sì?")
            else:
                input("\n[Invio per parlare, Ctrl+C per uscire] ")
            print("Ti ascolto...")
            testo = orecchio.ascolta()
        except KeyboardInterrupt:
            break
        if not testo:
            print("(non ho sentito nulla)")
            continue
        print(f"Tu: {testo}")
        if e_uscita(testo):
            break
        risposta = cervello.chiedi(testo)
        print(f"Jarvis: {risposta}")
        parla(risposta)
    parla("Arrivederci, signore.")


def main():
    p = argparse.ArgumentParser(description="JARVIS, assistente vocale")
    p.add_argument("--testo", action="store_true", help="solo tastiera, niente voce")
    p.add_argument("--wake", action="store_true", help="attivazione con 'Hey Jarvis'")
    args = p.parse_args()

    cervello = Cervello()
    if args.testo:
        modalita_testo(cervello)
    else:
        modalita_voce(cervello, wake=args.wake)


if __name__ == "__main__":
    main()
