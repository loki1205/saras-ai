# Demo: a scripted standup

`saras demo <meet-link>` runs a 1-2 minute standup for showing Saras off. Pretend teammates (Priya and Arjun in
the shipped script) join the call as extra bots and say their lines; Saras joins as usual and answers for real:
quick answers from `update.md`, Gemini for the rest, your cloned voice. You can be in the call too (Saras keeps
speaking: the demo turns on `--speak-anyway`).

```bash
saras prepare          # or write update.md by hand (Yesterday: / Today: / Blockers: lines)
saras warm
saras demo https://meet.google.com/abc-defg-hij
```

1. The teammates' voices are made first, on your computer: macOS's built-in `say` (Veena and Rishi are Indian
   English voices; add them in System Settings > Accessibility > Spoken Content > System Voice > Manage Voices),
   or Kokoro on other systems (`pip install -e ".[local]"`).
2. The bots start one after another (each takes about 2 minutes to knock on a laptop; starting them together
   overloads it). Admit them
   **one at a time**, in the order the terminal shows, when it says `>>> Admit ... now` (admitting two bots at the
   same moment can break one). A teammate that fails is started once more.
3. Saras introduces itself and voices its answers ahead (about 30 seconds), then the script starts.
4. Lines marked `who = "you"` are printed in the terminal for you to say. The script waits for you (up to 30 s).
5. At the end the teammates leave, then Saras leaves and sends the briefing.

Change the script by copying `demo/standup.toml` and passing `--script my-demo.toml`. `{owner}` becomes your name;
`wait_for_saras = true` makes the next line wait until Saras has answered.

Each bot runs its own browser inside Attendee's Docker containers. If a bot fails to join, give Docker more
memory (Docker Desktop > Settings > Resources: 6 GB or more for three bots).


**On an Apple Silicon Mac** the bots are slow and drop audio (Attendee's Chrome is Intel-only and gets translated).
Run the demo in a free GitHub Codespace instead: [docs/codespaces.md](codespaces.md).
