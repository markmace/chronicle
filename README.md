# Chronicle

One place for your reminders, calendar and notes, that you and your AI assistant can both work in.

![The plan: a week of events and to-dos](docs/plan.png)

It runs on a small server of your own, for one person. Your things stay where you already use them:

- **Reminders** show up, and alert, in Apple Reminders.
- **Events** are the ones in your Google Calendar.
- **Notes** are plain Markdown files in a private GitHub repository of yours, with their full history.

## What it does

- **Plan** shows the weeks ahead: events, to-dos, and anything you jot down for a day or a week. Things can be dragged to another day.
- **Notes** opens any note to read or type in. It saves by itself, and if your assistant changed the same note meanwhile, both changes are kept.
- **Search** looks through everything at once. A search can be saved as a view, which then shows in the sidebar.
- **Your assistant** (Claude, ChatGPT or another that supports MCP) can do all of this too, just by being asked: "move my run to Saturday", "plan next week with me".

![A note open beside the list of notes](docs/note.png)

### Adding things quickly

Type in the box at the top of the plan:

| Type | Get |
|---|---|
| `call plumber` | A to-do for someday |
| `fri bagels` | A to-do on Friday |
| `tomorrow 5:30 dinner` | An event |
| `! tomorrow 9am call mom` | A reminder that alerts |
| `fri - maybe the library` | Just text on that day |

`[[` links to a note, and `#words` are tags. On a computer, press `?` for the keyboard shortcuts.

## Setting it up

You need:

- a small server with Ubuntu 24.04 that you can reach as root, with ports 22, 80 and 443 open
- a **private** GitHub repository for your notes, with at least one file on its `main` branch (an existing folder of Markdown notes is fine)

**1. Install.** On the server:

```bash
git clone https://github.com/markmace/chronicle.git && cd chronicle && ./setup.sh
```

It asks for your notes repository and time zone, installs Docker if needed, and prints your page's address and passwords. To use your own domain, point both `my.domain` and `app.my.domain` at the server and run `./setup.sh my.domain`.

**2. Connect the notes.** Setup also prints a key. Add it to your notes repository under Settings > Deploy keys, tick "Allow write access", then run `./chronicle backup`.

**3. Connect Apple Reminders.** Use the Apple account details that setup printed.

- **iPhone:** Settings > Apps > Calendar > Calendar Accounts > Add Account > Other > Add CalDAV Account. Keep Reminders on.
- **Mac:** System Settings > Internet Accounts > Add Account > Add Other Account > CalDAV account > Manual. Keep Reminders on.

**4. Connect Google Calendar** (optional).

1. In the [Google Cloud console](https://console.cloud.google.com), make a project, turn on the Google Calendar API, create a service account, and download a JSON key for it.
2. In Google Calendar, share your calendar with the service account's email address and allow it to make changes to events.
3. Copy the key to the server and run `./chronicle google key.json "Personal=you@gmail.com"`.

Any other calendar can be added to look at, but not change, with `./chronicle add-calendar "Name"` and its private iCal link.

**5. Connect your AI assistant** (optional). In its settings, add a custom connector or MCP server with the address that ends in `/mcp`, and sign in with the page's password.

- **Claude, ChatGPT, and apps on your own computer** (such as Claude Code, Cursor or VS Code) are allowed from the start. Your plan has to include custom connectors.
- **Any other assistant** has to be allowed first, so that nobody else can receive your sign-in. Find its OAuth callback address in its documentation, then run `./chronicle allow-app "Name" https://its/callback/address`.

## Everyday commands

Run these in the `chronicle` folder on the server:

| Command | What it does |
|---|---|
| `git pull && ./setup.sh` | Installs the newest version |
| `./chronicle info` | Shows the addresses and passwords |
| `./chronicle logs` | Shows the server's recent messages, for when something goes wrong |
| `./chronicle backup` | Backs up the reminders now (it also happens every 30 minutes) |
| `./chronicle calendars` | Lists the connected calendars |
| `./chronicle sign-out-everywhere` | Signs out all assistants and browsers |

Run `./chronicle help` for the rest.

To do it from your own computer instead, clone this repository there and set `CHRONICLE_HOST=root@ADDRESS`. Then `./remote push` installs the newest version, and `./remote logs` and the others run on the server.

**If you lose the server:** set up a new one with the same notes repository, then run `./chronicle restore`. Reminders are backed up to the `chronicle-backup` branch there. The new server has new passwords, calendars need connecting again, and the order you gave to items within a day is not backed up.

## Good to know

- A reminder with a time alerts. One with only a date doesn't.
- iPhones check for changes about every 15 minutes, so a reminder added elsewhere for a few minutes from now can arrive late.
- Repeating reminders are created, moved and ticked off in Apple Reminders.
- Events with guests, events made from Gmail, and whole repeating series are changed in Google Calendar.
- `.env` and `keys/` on the server hold your passwords and keys. Git ignores them; keep it that way.

## Changing the code

The server is Python, in `app/chronicle/`, and the page is plain JavaScript, in `app/chronicle/static/`. To run the tests:

```bash
cd app && pip install -r requirements.txt pytest radicale && pytest
```

Only the note editor needs building, after a change in `editor/`:

```bash
cd editor && npm ci && npm run build
```

## License

[MIT](LICENSE)
