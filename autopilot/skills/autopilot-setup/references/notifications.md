# Notifications (Setup Stage 6)

How ralphex tells the user that a run ended, with success or with a failure.

```
ask ─┬─ none ─────────────────────────────────────────────────────────┐
     └─ channel ─► prepare ─► values, "done" ─► on ─► check ─► test? ─┴─► another ralphex setting?
```
**Note:** the user types each value into the global ralphex config. A test
message goes out only after a yes. `AP` is the driver ("Paths" in
`SKILL.md`), and "Interaction Rules" there apply to every question below.

The values are personal. They go only into the global ralphex config, never
into a file of a repository, and setup never prints them. `AP notify` is not a
channel: it is the desktop notice of the chat.

## Ask for Notifications

Run `AP notifications`. It only reads, and it prints no value. Ask in plain
text with numbered options, not in a dialog: there are too many options.

**A new user** (`on` is empty) gets these options:

| Option | Effect |
|---|---|
| None (default) | nothing changes |
| Telegram | a Telegram bot sends the message |
| Slack | a Slack bot posts it |
| Email | an SMTP server sends it |
| Webhook | each address gets one POST |
| Custom script | a script of the user gets the result |

**An existing user** first sees the channels that are on, with the names of
their `missing` values and of `repo_overrides`. Never show a value. Ask which
one:

| Option | Next step |
|---|---|
| Keep them (default) | nothing changes |
| Change a channel | "Set Up a Channel" |
| Add a channel | "Set Up a Channel" |
| Turn a channel off | "Turn a Channel Off" |

Set up one channel at a time.

## What Each Channel Needs

| Channel | Needed values | Secret values | Tell the user |
|---|---|---|---|
| `telegram` | `notify_telegram_token`, `notify_telegram_chat` | `notify_telegram_token` | "Telegram Token and Chat ID" below |
| `slack` | `notify_slack_token`, `notify_slack_channel` | `notify_slack_token` | a bot token (`xoxb-...`) with the right `chat:write`, and the bot invited to the channel. Give the channel ID, or its name with no `#` (a name also needs `channels:read`) |
| `email` | `notify_smtp_host`, `notify_email_from`, `notify_email_to` | `notify_smtp_password` | for a login, also fill the user name and the password. Most servers need the two commented lines too: `notify_smtp_port = 587` and `notify_smtp_starttls = true`. Without them, a run uses port 25 and no STARTTLS |
| `webhook` | `notify_webhook_urls` | `notify_webhook_urls` | `http` or `https` addresses with commas between them. Each one gets plain text |
| `custom` | `notify_custom_script` | none | the full path (or `~/...`) of a script that can run. It reads JSON on stdin, and exit code 0 means success |

## Set Up a Channel

When the channel has no `missing` value and the user keeps the values, start
at step 3.

1. Run `AP notifications --prepare <channel>`. It adds the empty value lines
   to the global ralphex config and sets mode 0600. Keep `path`, `lines` and
   `editor`.
2. Ask for the values in plain text, with the notes of the table above:

   ```
   Put your <channel> values into this file.
     File:    <path>
     Lines:   <line>: <key>   (one line for each value)
     Command: <editor>
   Run the command in your own terminal, save the file, then reply "done".
   ```

   When `editor` is null, give the file and the lines for any editor. Send a
   push notification and end the turn. Wait for "done" with no time limit and
   with no dialog ("Showing a Question" in
   `../../autopilot/references/hosts.md`). The channel is optional: after
   "skip", leave it off.
3. After "done", run `AP notifications --on <channel>`. With
   `error: missing_values`, name the `missing` keys, run step 1 again for the
   current lines and ask again.
4. Check with `AP doctor --json`: `notify.on` has the channel, and
   `setup_gate.required` has no `notify:` item. For such an item, follow
   "A Setting That Stops Runs". When `notify.on` lacks the channel, the
   `notify_channels` line of `.ralphex/config` replaces the global list. Name
   that file: autopilot writes no `notify_*` value into it, so the user edits
   it by hand. When `readable_secret_files` lists the global file, follow
   "Protect the Files" in `classifier-key.md`.
5. Ask: "Send one test message now?" Send it only after a yes, with
   `AP notifications --test <channel>`. A host with a sandbox needs network access for it.

| Result | Action |
|---|---|
| `sent` | say that the message went out, and ask the user to look for it |
| `error: send_failed` | show `detail`: it holds no secret. Offer to correct the values (step 1) and test again, to keep the channel or to turn it off |
| `error: bad_values` | name the `keys`. The user corrects these lines, then test again |
| `error: missing_values` | go back to step 1 |

The test uses only the global file. When `repo_overrides` names a value of
this channel, say that the test did not use that value. ralphex calls Telegram
at the start of each run, so a wrong token can stop runs. After a failed
Telegram test, recommend to correct the value or to turn the channel off.

| Refusal of step 1 or 3 | Action |
|---|---|
| `error: ralphex_missing` | go back to Stage 3 and install ralphex.windows |
| the global file is inside a Git repository | autopilot does not write it. Name the keys of the channel and `notify_channels`, and the user edits the file by hand |

### A Pasted Secret

A secret goes in through the editor. Never offer to paste it. When the user
pastes one anyway, store it with
`AP config-set <path> <key> --value-stdin --private` and never print it
("A Pasted Key" in `classifier-key.md`).

## Telegram Token and Chat ID

Show these steps to the user:

1. In Telegram, open a chat with `@BotFather` and send `/newbot`.
2. Give the bot a name, then a user name that ends in `bot`.
3. BotFather replies with the token. It is a secret. It goes into
   `notify_telegram_token`.
4. Open a chat with the new bot and send it one message: a bot cannot start a
   chat.
5. In your own browser, open
   `https://api.telegram.org/bot<token>/getUpdates`.
6. Find `"chat":{"id":...}`. That number goes into `notify_telegram_chat`.
   When `result` is empty, send one more message and open the page again.

| Target | Value of `notify_telegram_chat` |
|---|---|
| a group | add the bot, send `/start@<bot user name>` there, then read the `id` (a negative number: keep the minus) |
| a public channel | add the bot as an administrator, then write the channel name with no `@` (ralphex adds it) |

The user does not paste the token or that page into the chat.

## Turn a Channel Off

Run `AP notifications --off <channel>`. It takes the channel out of the global
list and keeps its values. When `on` still has the channel, the
`notify_channels` line of `.ralphex/config` turns it on. Ask, then run
`AP config-unset .ralphex/config notify_channels`: the global list then
applies.

## A Setting That Stops Runs

A `notify:` item of `setup_gate.required` stops every run, so it has no skip.
Show its `text` and `fix`, and ask before a change of a file.

| Item | Fix |
|---|---|
| `notify:<channel>` (on, with a missing value) | "Set Up a Channel", or "Turn a Channel Off" |
| `notify:unknown_channel` | in the global file, `AP config-set <file> notify_channels --value "<the names of on>"`. The user edits a repository file by hand |
| `notify:<key>` (a value that ralphex cannot read) | `AP config-unset <file> <key>` comments the line out. Or the user types a good value |

Run `AP doctor --json` again after each fix. When the item stays, the line has
a form that these commands do not change (`key: value`). The user then edits
it by hand.

## Another ralphex Setting

After the channels, also after "None", ask: change another ralphex setting?
The default is nothing. Run `AP config-summary` and show the list of
Reconfigure Mode (`reconfigure.md`). This is also the "anything else" question
of Stage 7, step 1. Ask it one time.
