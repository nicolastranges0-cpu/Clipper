# Clipper Stream Chaos

Trova i momenti che stanno esplodendo nelle live (qualsiasi gioco o tema), li giudica con Claude, li monta in verticale da solo e li programma su YouTube Shorts, TikTok e Instagram.

## Se non esce niente
`clipper.bat check` dice subito cosa manca (login Claude, chiave Groq, canali collegati).
Il caso più comune è il login di Claude scaduto: apri `login-claude.bat`, scrivi `/login`, poi `/exit`.

## Come lavora
1. **Trend**: una volta al giorno legge clip Twitch del momento, YouTube, ricerche Google e i nostri risultati, e scrive un playbook (temi, streamer, titoli). Gli streamer esplosi si aggiungono da soli alla ricerca.
2. **Fonti**: clip Twitch più viste di circa 50 canali (in `config.yaml`), video YouTube sui temi del giorno, Shorts già virali, live.
3. **Giudizio**: Claude guarda fotogrammi e trascrizione. Scarta chiacchiere e contenuti rischiosi (film, sport in TV, musica, minori, tragedie).
4. **Montaggio automatico**:
   - webcam sopra e gioco sotto, persona a tutto schermo, oppure gioco in grande su sfondo sfocato;
   - punch-in sui picchi di volume e taglio delle pause morte;
   - sottotitoli a blocchi con parole chiave evidenziate, hook e una riga di contesto;
   - volume uniforme a -14 LUFS.
5. **Pubblicazione**: 3 slot al giorno. Con `BUFFER_API_KEY` usa l'API ufficiale di Buffer, altrimenti il browser del PC. Un invio senza conferma non viene mai ripetuto (niente doppioni).

## Farlo girare senza PC (cloud di Claude Code)
Ogni giro parte su una macchina cloud, lavora e si spegne. La frequenza massima è un giro ogni ora.

1. **GitHub**: crea un repository **privato** e carica questa cartella. `.gitignore` esclude già chiavi, dati e login.
2. **Buffer** (piano gratuito, 3 canali): collega YouTube, TikTok e Instagram (Instagram deve essere business o creator). Crea una chiave su https://publish.buffer.com/settings/api con i permessi per i post, `assets:read` e `assets:write`.
3. **Ambiente** su https://claude.ai/code:
   - *Setup script*: il contenuto di `cloud/setup.sh`;
   - *Variabili*: `GROQ_API_KEY=network-secret` e `BUFFER_API_KEY=network-secret` (proprio questa parola, non le chiavi);
   - *Network secrets* (tipo Bearer, dopo aver salvato l'ambiente): chiave Groq per `api.groq.com`, chiave Buffer per `api.buffer.com` e `uploads.buffer.com`;
   - *Rete*: Limited, con questi domini:
     ```
     *.twitch.tv
     *.ttvnw.net
     *.jtvnw.net
     *.twitchcdn.net
     *.cloudfront.net
     api.groq.com
     api.buffer.com
     uploads.buffer.com
     ```
4. **Attività pianificata** sul repository, con istruzione: `Segui cloud/ROUTINE.md`.
5. Prima di accenderla: `clipper.bat cloud export` (salva la memoria di ciò che è già uscito) e `clipper.bat schedule --remove` (spegne i giri sul PC, altrimenti pubblicano entrambi).

Agente dei commenti: seconda attività con istruzione `Segui cloud/COMMENTI.md`. La chiave Buffer deve avere anche
`engagements:read` e `engagements:write`.

Dal cloud si usano solo le clip Twitch: YouTube di solito blocca i download dai server.

## Comandi
| Comando | Cosa fa |
|---|---|
| `clipper.bat check` | diagnosi |
| `clipper.bat run` | giro completo sul PC |
| `clipper.bat run --video URL` | analizza un video specifico |
| `clipper.bat trends` | aggiorna l'analisi di cosa va virale |
| `clipper.bat publish` | programma le clip pronte |
| `clipper.bat dashboard` | elenco clip su http://localhost:8000 |
| `clipper.bat schedule` / `schedule --remove` | accende / spegne i giri automatici sul PC |

## Da sapere
- Ripubblicare clip altrui può portare a reclami di copyright e all'esclusione dalla monetizzazione di YouTube ("contenuti riutilizzati"), anche con il credito. Meglio streamer che autorizzano i clipper.
- L'automazione dal browser viola le regole delle piattaforme; l'API ufficiale no.
