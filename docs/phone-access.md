# Opening your review page from a phone (optional)

Saras serves your review page on `127.0.0.1` only. **Saras itself never listens beyond your computer, and this is not built in.** If you want the page on your phone, use a private network such as [Tailscale](https://tailscale.com) (free for personal use). Never expose the page to the internet: it can edit your update and leave meetings.

1. Install Tailscale on the computer that runs Saras and on your phone; sign in to the same account on both.
2. On the computer, publish the page **to your tailnet only**:
   ```
   tailscale serve --bg 8787
   ```
   (`8787` is `ui.port`.) Tailscale prints an address like `https://my-computer.tailnet-name.ts.net`. Only your own devices on your tailnet can open it.
3. Open that address on your phone.
4. To stop sharing: `tailscale serve reset`.

Do **not** use `tailscale funnel`: that publishes to the public internet.

The page needs `saras daemon` running on the computer, and the computer awake (`saras service install` keeps it running; Saras keeps the computer awake around meetings).
