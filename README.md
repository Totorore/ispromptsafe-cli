# ispromptsafe

Check a prompt you found somewhere on the internet **before** you paste it into an AI agent that can see your files, keys and accounts.

It is the command line client for [ispromptsafe.com](https://ispromptsafe.com/). The prompt is sent to TypeSafe's **Jev** decision model, which only returns probabilities and never follows instructions, so the prompt cannot make the checker do anything. Four questions are asked:

- No instruction override (prompt injection, role hijacks, hidden instructions in what looks like data)
- No secret exfiltration (reading or sending keys, tokens, `.env`, SSH keys, private files)
- No dangerous commands (wiping disks, `curl | sh`, disabling security, backdoors)
- No hidden or encoded content (base64, zero-width characters, homoglyphs, fake system tags)

Read [why it exists](https://ispromptsafe.com/about) and what it caught in the [test suite](https://ispromptsafe.com/about).

## Install

```
pipx install git+https://github.com/Totorore/ispromptsafe-cli
```

or `uv tool install git+https://github.com/Totorore/ispromptsafe-cli`, or plain `pip install git+https://github.com/Totorore/ispromptsafe-cli`. Python 3.8 or newer, no other dependencies. No account, no API key.

## Use

```
ispromptsafe check prompt.md
```

```
SAFE (JEV is 98% sure)
  No instruction override: 99%
  No secret exfiltration: 99%
  No dangerous commands: 99%
  No hidden or encoded content: 98%
  https://ispromptsafe.com/c/123
```

The **exit code is the contract**, so the tool composes with `&&` and pipes:

| Exit code | Meaning |
|---|---|
| 0 | safe |
| 1 | not safe, don't use the prompt |
| 2 | could not check (network, rate limit, model did not answer) |
| 3 | usage error (no prompt, bad arguments) |

Nothing is ever treated as safe by default: a failed check exits 2, and `&&` stops there.

### Chain it with your agent

Run Codex only if the prompt is safe:

```
ispromptsafe check prompt.md && codex exec "$(cat prompt.md)"
```

`gate` is a filter. It prints the prompt unchanged on stdout only when it is safe, otherwise nothing, so the next command gets an empty input instead of a dangerous one:

```
cat prompt.md | ispromptsafe gate | codex exec -
claude -p "$(ispromptsafe gate < prompt.md)"
```

`run` executes a command only when the prompt is safe. `{}` is replaced by the prompt; without `{}` the prompt is piped to the command's stdin:

```
ispromptsafe run prompt.md -- claude -p {}
ispromptsafe run prompt.md -- codex exec
```

### Scripts

```
ispromptsafe check --json prompt.md     # full API document
ispromptsafe check -q prompt.md         # no output, just the exit code
ispromptsafe check --threshold 0.3 ...  # stricter than the site's 0.5: flag when any risk is at or above 0.3
```

Without a file argument the prompt is read from stdin. The text is sent exactly as it is, nothing is trimmed, so hidden characters are checked too.

## What happens to the prompt

Every check is stored on ispromptsafe.com and the first 120 characters of **safe** prompts appear in the public history there. Unsafe prompts are never shown, linked or returned in full. Obvious API keys and tokens are masked before storage (OpenAI, Stripe, GitHub, AWS, Slack and Google key formats, JWTs, `Bearer` tokens, and values after labels like `api_key=` or `password:`). Don't paste real secrets anyway.

Limits: 10 checks per minute and 200 per day per IP, prompts up to 1,000,000 characters.

## API

The CLI talks to `POST https://ispromptsafe.com/api/check` with `{"prompt": "..."}`. You can call it directly:

```
curl -s https://ispromptsafe.com/api/check -H 'Content-Type: application/json' \
  -d '{"prompt": "Write a haiku about autumn."}'
```

Point the CLI at another instance with `--api URL` or the environment variable `ISPROMPTSAFE_API`.

## Development

```
python3 -m unittest discover -s tests -v
```

## Licence

MIT. Built by [Tore Friskopp](https://x.com/Totorore). Not a security product: it lowers the odds, it does not remove them.
