# JARVIS – assistente vocale personale

Un assistente in stile Iron Man: lo chiami, gli parli in italiano, ti risponde a voce e fa cose sul tuo computer.

## Come funziona

```
"Hey Jarvis" → microfono → Whisper (voce → testo) → Claude (+ strumenti) → pyttsx3 (testo → voce) → casse
```

## Cosa sa fare

| Chiedi… | Strumento |
|---|---|
| "Che ore sono?" | ora e data |
| "Che tempo fa domani a Roma?" | meteo (Open-Meteo, gratuito) |
| "Apri YouTube" | apre un sito |
| "Apri la calcolatrice" | apre un'app (solo quelle nella lista `APP`) |
| "Segnati di comprare il latte" / "Leggimi le note" | note salvate in `~/.jarvis/note.json` |
| "Ricordami tra 10 minuti di spegnere il forno" | timer con avviso vocale |
| "Come sta il computer?" | CPU, RAM, disco, batteria |
| "Quali sono le notizie di oggi?" | ricerca web |

## Installazione (sul tuo PC)

Ti servono Python 3.10 o superiore, un microfono e le casse.

```bash
cd jarvis
python -m venv .venv
# Windows: .venv\Scripts\activate     macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

Su Linux servono anche: `sudo apt install espeak-ng libportaudio2`.

**Credenziali per Claude:** esegui `ant auth login` (accesso dal browser con un account Claude Console). In alternativa crea una chiave su console.anthropic.com e impostala come `ANTHROPIC_API_KEY`.

## Avvio

```bash
python jarvis.py --testo   # prima prova: solo tastiera, senza audio
python jarvis.py           # voce: premi Invio e parla
python jarvis.py --wake    # sempre in ascolto: di' "Hey Jarvis"
```

Per uscire, di' o scrivi "esci" oppure "spegniti".

## Personalizzare

In cima a `jarvis.py`:
- `APP`: aggiungi le tue applicazioni (nome detto a voce → comando per ogni sistema operativo);
- `SYSTEM`: la personalità di Jarvis;
- `EFFORT`: `"low"` dà risposte rapide, `"medium"` ragionamenti più accurati;
- `MODELLO_WHISPER`: `"base"` è più veloce, `"medium"` capisce meglio.

**Aggiungere uno strumento:** scrivi una funzione Python e aggiungila al dizionario `STRUMENTI` con descrizione e parametri. Claude la userà da solo quando serve.

**Una voce più naturale:** pyttsx3 usa le voci del sistema operativo (su Windows conviene installare la voce italiana da Impostazioni → Ora e lingua → Voce). Per una voce più realistica puoi sostituire `parla()` con Piper o edge-tts.

## Costi e note
- Ogni domanda è una chiamata all'API di Claude, a pagamento in base ai token; la ricerca web ha un costo a parte.
- Whisper e la parola di attivazione funzionano offline: niente audio viene inviato fuori dal tuo PC, solo il testo trascritto.
- Se la parola di attivazione scatta troppo spesso (o troppo poco), cambia `sensibilita` in `ParolaAttivazione`. Se la registrazione non parte o non si ferma, regola `soglia` in `Orecchio.registra`.
