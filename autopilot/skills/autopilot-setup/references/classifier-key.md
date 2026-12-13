# Classifier and Key (Setup Stages 2, 4 and 5)

Which classifier routes the calls, and how its key gets into the global
config of agrouter.

```
2 ask ─┬─ TypeSafe or OpenAI ─► 3 install agrouter ─► 4 AP classifier --provider ─► 5 ask for the key
       │                                                                             │ "done"
       │                                                  key_set false: ask again ◄─┴─► key_set true: next
       └─ "No router" ─► 3 no agrouter ─► 4 direct recipe ─► check again (no Stage 5)
```
**Note:** Stage 2 only asks. The write comes after agrouter is installed.
Setup waits at the key until it is set. `AP` is the driver ("Paths" in
`SKILL.md`), and "Interaction Rules" there apply to every question below.

## Ask for the Classifier (Stage 2)

Run `AP classifier`. It only reads, and it never prints a key.

**A new user** (no key and no router config) gets three options:

| Option | Effect |
|---|---|
| TypeSafe (Recommended) | agrouter chooses the model and the effort with a TypeSafe key |
| OpenAI | the same with an OpenAI key |
| No router | Claude Code or Codex runs directly with fixed models: no agrouter and no key |

When `repo_provider` is set, this repository names its provider already, and
its file wins. Name `.agrouter/config` and mark that provider
"(Recommended)" in place of TypeSafe. For another pick, also do step 2 of
"Change the Provider".

Only ask, and keep the answer for the later stages. Do not run
`AP classifier --provider` now: it needs the template of agrouter, and
Stage 3 installs agrouter. "No router" is a setting of one repository, so
do not offer it outside a Git repository.

**An existing user** sees the current `provider`, where it comes from
(`provider_source`) and if a key is set. Ask which one:

| Option | Next step |
|---|---|
| Keep it (default) | nothing changes; with `key_set` false, Stage 5 asks for the key |
| Change its key | Stage 5 |
| Change the provider | "Change the Provider", then Stage 5 |
| No router | "No Router" in `repo-config.md` |

With the `key` argument there is no Stage 4. So after a "No router" pick,
follow "No Router" in `repo-config.md` at once.

## Write the Provider (Stage 4)

After Stage 3 installed agrouter, run `AP classifier --provider typesafe` (or
`openai`). It creates the global config when it is missing, and adds only
the missing lines to a file with content. Skip it when the provider stays
and `line` is not null. When `repo_provider` is this provider already, it
adds only the key line, so the other repositories keep their provider.

| Result | Action |
|---|---|
| `ok: true` | keep `path`, `section`, `line` and `editor` for Stage 5 |
| `error: agrouter_missing` | go back to Stage 3 and install agrouter |
| the file is inside a Git repository | autopilot does not write it: recommend `AGROUTER_CLASSIFIER_API_KEY`, or show the lines of "Classifier and Key" in `config-recipes.md` for an edit by hand |

### Change the Provider

1. Run `AP classifier --provider <new>`. The key of the old provider stays
   in its section, so a change back needs no new key.
2. The repository file wins over the global file. When `repo_provider`
   names another provider, name `.agrouter/config` and ask before this
   change: `AP config-set .agrouter/config classifier_provider --section
   agrouter --value <new>`. After a no, say that this repository keeps the
   old provider and its key.
3. When `env_key_set` is true, follow "A Key in the Environment".

## Ask for the Key (Stage 5)

Skip this stage after "No router", and when a key is set and the user keeps
it.

First run `AP classifier`. Do "Write the Provider" now when `line` is null, or
when the answer of Stage 2 is another provider than `provider`. Stage 4 does
not always do it: the `key` argument has no Stage 4, and the `new` path skips
a stage that is done.

Ask in plain text, with the values of `AP classifier`:

```
Put your <TypeSafe or OpenAI> key into this file.
  File:    <path>
  Line:    <line>: type the key after "api_key =" in [<section>]
  Command: <editor>
Run the command in your own terminal, save the file, then reply "done".
```

- When `editor` is null, give the file and the line for any editor.
- On Windows, the command opens Notepad. Tell the user the line number.
- Send a push notification (`AP notify --text T` with no push tool), and end
  the turn. Wait for "done" with no time limit ("Showing a Question" in
  `../../autopilot/references/hosts.md`).

After "done", run `AP doctor --json` and read `router_config.key_set`:

| `key_set` | Action |
|---|---|
| `true` | confirm it in one line, without the key, and continue |
| `false` | say that the key is still missing. Run `AP classifier` again for the current line, show the same question and wait for "done". Repeat until `key_set` is true |

Setup never continues without the key. There is no "later" and no skip. A
user who wants no key chooses "No router": follow "No Router" in
`repo-config.md`.

The other way is `AGROUTER_CLASSIFIER_API_KEY` in the shell profile or the
secret manager of the user. Nothing is stored then. The user restarts the
terminal and the chat before the check.

## The Place of Each Setting

The repository names the provider. The address and the key come from the
user, so a cloned repository cannot send the key to another place:

```
repository .agrouter/config          global config of the user
classifier_provider = openai    ──►  [classifier.openai]    api_key, url
classifier_provider = typesafe  ──►  [classifier.typesafe]  api_key, url
```
**Note:** one global file holds a section for each provider. Each repository
selects one of them. A section with no `url` uses the address that agrouter
knows.

| Setting | User: global config | Repository: `.agrouter/config` |
|---|---|---|
| `classifier_provider` | the default for repositories with no own value | `typesafe` or `openai` |
| `api_key` | yes, one for each provider | never |
| `url` | only for another address than the one of the provider, for example a proxy | never |
| `long_context`, `request_tokens`, `bytes_per_token`, `timeout` | yes | yes |

Setup lists a wrong place as a required item `router_place:<key>`. Show the
item, say what moves where, and ask before each change:

| Item | Fix |
|---|---|
| `router_place:url` | `AP config-unset .agrouter/config url --section classifier.<provider>` for each section that sets it. For the normal address of the provider, nothing more is necessary. For another address, show it and ask if the user trusts it and wants it for every repository. Only after a yes, run `AP config-set <global config> url --section classifier.<provider> --value <url>` before the first command |
| `router_place:api_key` | The user deletes the line (a commented line still holds the key) and types the key into the global config ("Ask for the Key"). When Git has the file, recommend a new key |
| `router_place:classifier_provider` | `AP config-set .agrouter/config classifier_provider --section agrouter --value typesafe` (or `openai`) |

Then run the check again, and offer to commit `.agrouter/config`. Two
providers need a key in both global sections. They do not work with
`AGROUTER_CLASSIFIER_API_KEY`: it replaces the key of each provider.

## A Key in the Environment

When `env_key_set` is true, say that `AGROUTER_CLASSIFIER_API_KEY` overrides
the file. Runs use that key for every provider, so it can be the key of the
old one. A new key in the file then has no effect. Tell the user how to
replace or clear it where the runner gets it:

| Place | Action of the user |
|---|---|
| Shell profile (`~/.zshrc`, `~/.bashrc`, `~/.profile`) | change or remove the `export AGROUTER_CLASSIFIER_API_KEY=...` line |
| App settings of the host (`env` in `~/.claude/settings.json`, `shell_environment_policy` in `~/.codex/config.toml`, or the same setting of another host) | change or remove the entry |
| Windows user variables | the commands of "PowerShell Setup Commands" in `../../autopilot/references/windows.md` |

Then the user restarts the terminal and the chat, because a running program
keeps its old variables. Run `AP classifier` again and read `env_key_set`.
Never print a line of these files: it holds the key.

## A Pasted Key

Never offer to paste a key: it stays in the chat history. When the user
pastes one anyway, store it at once with `--value-stdin --private` ("Classifier
and Key" in `config-recipes.md`) and never print it. Say that it stays in
the chat history, and recommend a new key later. The same rule covers a
notification secret.

## Protect the Files

`doctor` lists in `readable_secret_files` each file with a secret that other
users of the computer can read. Show `chmod 600 <file>` for each one, ask,
and run it after a yes. The list is empty on Windows.
