# Project constraints

- Do not spawn or delegate to sub-agents. Work in the main conversation only.
- Runtime target: MacBook / macOS. "Windows" describes the UI style, not the OS.
- The primary workflow is local audio -> evidence pack -> GPT interpretation ->
  user-approved range reanalysis -> GPT. No automatic API requests or uploads.
- Never modify input audio. No editing, effects, source separation, or recording.
- Separate measured values, estimates, and unimplemented measurements. Do not
  infer breaths, syllables, vocal pitch, emotions, or identity from mix statistics.
- Keep the carbonara tab. Exclude it from the evidence export.
- Use bounded memory, cancellable processing, and synthetic fixtures in tests.
- Do not commit real user audio, generated evidence packs, credentials, or venvs.
