![Painted cards swirling out of a treasure chest in a candle-lit tavern](assets/banner.png)

# Discord Card Bot

Draws random cards from sets you define, with images. Each Discord server has its own sets.

## Commands

| Command | What it does | Who |
|---|---|---|
| `/draw tarot` | Draws one card from the set `tarot` | Everyone |
| `/draw tarot 3` | Draws 3 different cards (up to 10) | Everyone |
| `/sets` | Lists the sets | Everyone |
| `/set create` | Creates an empty set | Manage Server |
| `/set import` | Adds many cards from a CSV file | Manage Server |
| `/set delete` | Deletes a set, after confirmation | Manage Server |
| `/card add` | Adds one card, with optional text and image | Manage Server |
| `/card remove` | Removes a card | Manage Server |
| `/card list` | Lists the cards in a set | Manage Server |

## How it works

1. A manager makes a set with `/set create` and fills it with `/card add`, or adds a whole
   list at once with `/set import`.
2. Anyone types `/draw` and the set's name, with a number after it to draw several cards.
3. The bot shows each card's name, description and image.

Every draw uses the full set, and every card has the same chance. A card can come up again on
the next draw, but never twice in the same draw. Capital letters in names don't matter.

Limits: 100 sets per server, 1000 cards per set, 5 MB per image (PNG, JPG, GIF or WebP).

## 1. Create the bot in Discord

1. Open <https://discord.com/developers/applications> and choose **New Application**.
2. On the **Bot** page, choose **Reset Token** and copy the token. Treat it like a password.
   The bot needs none of the "Privileged Gateway Intents".
3. On the **OAuth2** page, under **URL Generator**, tick the scopes `bot` and
   `applications.commands`. No bot permissions are needed.
4. Open the generated URL and add the bot to your server.

## 2. Run it on your PC

First check that the computer can reach Discord. This should print `wss://gateway.discord.gg`:

```powershell
Invoke-RestMethod https://discord.com/api/v10/gateway
```

If it times out, the network is blocking Discord and the bot can't work there. Being able to
use Discord in a browser through a proxy isn't enough, because the bot connects directly.
You can skip this section and go straight to the VPS.

In PowerShell, in this folder:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
notepad .env
.\.venv\Scripts\python.exe main.py
```

Paste the token after `DISCORD_TOKEN=` when Notepad opens. The bot is ready when it says
`Connected as ...`. Press Ctrl+C to stop it. If the commands don't show up in Discord,
restart Discord.

To try it out, use `/set import` with `examples/major-arcana.csv`, then `/draw`.

## 3. Host it on a Windows VPS

Do all of this on the VPS, in PowerShell opened with **Run as administrator**.

**Check the connection.** This should print `wss://gateway.discord.gg`:

```powershell
[Net.ServicePointManager]::SecurityProtocol = 'Tls12'; Invoke-RestMethod https://discord.com/api/v10/gateway
```

**Install Python for all users.** Use this installer: the main download button on python.org
installs Python for one user only, which doesn't work for a background task.

```powershell
$ProgressPreference = 'SilentlyContinue'
Invoke-WebRequest https://www.python.org/ftp/python/3.14.8/python-3.14.8-amd64.exe -OutFile "$env:TEMP\python-setup.exe"
Start-Process "$env:TEMP\python-setup.exe" '/passive InstallAllUsers=1 PrependPath=1' -Wait
```

**Download the bot** to `C:\card-bot`. Running this again later updates it, and keeps your
token and cards:

```powershell
$ProgressPreference = 'SilentlyContinue'
Invoke-WebRequest https://github.com/alighasem1404/discord-card-bot/archive/refs/heads/main.zip -OutFile "$env:TEMP\card-bot.zip"
Expand-Archive "$env:TEMP\card-bot.zip" "$env:TEMP\card-bot" -Force
New-Item -ItemType Directory -Force C:\card-bot | Out-Null
Copy-Item "$env:TEMP\card-bot\discord-card-bot-main\*" C:\card-bot -Recurse -Force
```

**Set it up.** Close PowerShell and open it as administrator again, so it finds Python. Paste
your token after `DISCORD_TOKEN=` when Notepad opens, then save and close it:

```powershell
cd C:\card-bot
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
notepad .env
```

To keep the cards you made on your PC, copy the PC's `data` folder into `C:\card-bot` now.

**Start it.** First stop the bot on your PC: never run it in two places at once, or both
copies will answer.

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install-task.ps1
```

The bot now starts with Windows, keeps running when you sign out, and restarts within
5 minutes if it stops.

| To | Do this, as administrator |
|---|---|
| See what it is doing | Open `logs\cardbot.log` |
| Restart it | Run `install-task.ps1` again |
| Update it | Run the download step, `setup.ps1`, then `install-task.ps1` again |
| Stop it | Run `install-task.ps1 -Remove` |
| Back up the cards | Stop it, then copy the `data` folder |

## Importing many cards

Make a CSV file with these columns. Only `name` is required:

```csv
name,description,image
The Sun,"Joy, success and vitality",sun.png
The Moon,"Illusion and dreams",moon.png
```

For images, put the files in a ZIP and attach it as `images`. The `image` column holds each
file's name. In Excel, save as **CSV UTF-8**. Discord limits how large an upload can be, so
split a large set into several imports if needed.

Cards already in the set are skipped. If the file has a mistake, nothing is imported and the
bot tells you which lines to fix.

## Tests

```powershell
.\.venv\Scripts\python.exe -m unittest
```
