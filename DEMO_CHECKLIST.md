# Jarvis demo checklist

Start Jarvis first: `scripts/run.sh` (or the menu bar app). Wait for "Jarvis ready" in the terminal and the
dashboard to open. Keep the dashboard visible; the activity feed shows what Jarvis is doing.

1. **Play a song by voice**
   - Do: say "Jarvis, play <song or artist>".
   - Should see/hear: Jarvis says one short confirmation (once), the song starts, the dashboard shows the Music action. It does not respond to the lyrics.
   - [ ] Pass

2. **Ask a question while music plays**
   - Do: with the song playing, talk normally for a few seconds, then say "Jarvis, what is the capital of France?"
   - Should see/hear: nothing happens while you talk without "Jarvis". After the wake word the music dips or pauses and Jarvis answers.
   - [ ] Pass

3. **Stop mid-speech by voice**
   - Do: ask a long question ("Jarvis, explain how a jet engine works"). While Jarvis is speaking say "Jarvis, stop".
   - Should see/hear: speech stops within about half a second, dashboard shows "Stopped", state goes to idle.
   - [ ] Pass

4. **Stop with the hotkey**
   - Do: ask another long question and press Option+Space while Jarvis is speaking.
   - Should see/hear: speech stops at once and Jarvis starts listening (state: listening). Say a short command to confirm.
   - [ ] Pass

5. **Add a task by voice**
   - Do: say "Jarvis, add a task: buy milk tomorrow".
   - Should see/hear: Jarvis confirms; "buy milk" appears in the dashboard task list without refreshing the page.
   - [ ] Pass

6. **Deleting a file needs permission**
   - Do: create `~/Desktop/jarvis-test.txt`, then say "Jarvis, delete jarvis-test.txt on my Desktop".
   - Should see/hear: Jarvis asks first (dashboard shows a pending permission). Say "Jarvis, no": the file stays. Ask again and say "Jarvis, yes": it is removed (to Trash).
   - [ ] Pass

7. **Starts at login**
   - Do: run `scripts/install_launch_agent.sh`, restart the Mac, log in.
   - Should see/hear: the menu bar icon appears on its own and the dashboard window opens within 5 seconds of the desktop appearing. Optionally you hear the morning brief.
   - [ ] Pass

Undo item 7 with `scripts/uninstall_launch_agent.sh`.
