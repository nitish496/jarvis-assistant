# Lessons from the code reviews

Jarvis went through 21 review rounds (passes 1 to 19, a check round, and a review by another model). Every bug
found got a test that failed before its fix; there are 241 of them in `tests/test_review_*.py` and
`tests/test_gemini_review.py`. `tests/test_guardrails.py` fails if any of them is deleted or skipped.

**Came back** marks a bug kind that was fixed, then found again in a later round, often because the earlier fix
caused it. That is why the fix rule in [AGENTS.md](../AGENTS.md) asks for a failing test first, the whole suite
before and after, and a review by someone who did not write the fix.

Tests below are in `tests/test_review_passN.py` (pN), `tests/test_review_check20.py` (c20) or
`tests/test_gemini_review.py` (gem).

## Understanding yes and no

**1. Spoken and typed yeses were missed, or non-answers counted as yes.** Came back.
What went wrong: "yes please", "yes, do it", a curly apostrophe or "ok thanks" were read the wrong way.
Fix: one shared yes/no rule for voice, typing and the dashboard, with whole phrases, not first words.
Stops it: `test_typed_yes_please_approves_a_waiting_question` (p1), `test_ok_thanks_is_not_an_approval` (p5),
`test_yes_then_no_is_not_an_approval` (p4), `test_voice_uses_the_shared_yes_no_lists` (p3),
`test_affirmations_are_yeses` (p18), `test_strong_refusal_with_a_yes_is_unclear` (p18).

**2. A yes went to the wrong question.** Came back.
What went wrong: with a job, a reminder and a draft all waiting, a yes approved an older or stopped one.
Fix: a yes answers only the newest open question, and only if it was said after that question.
Stops it: `test_yes_answers_the_job_that_asked_last` (p4), `test_second_yes_reaches_the_second_job` (p5),
`test_yes_before_the_job_question_is_not_its_answer` (p15),
`test_yes_after_the_asking_job_was_stopped_allows_nothing` (p17),
`test_repeated_yes_does_not_reach_an_older_question` (p17).

**3. Stop and cancel were heard as something else.** Came back.
What went wrong: "stop it" or "cancel" after a question was taken as an answer, or did not stop speech.
Fix: stop words are checked first, everywhere, before anything else reads the sentence.
Stops it: `test_bare_stop_after_a_job_question_is_still_a_stop` (p4), `test_typed_stop_phrase_also_interrupts` (p6),
`test_spoken_stop_it_to_a_question_stops_too` (p8), `test_cancel_to_a_job_question_is_heard` (p17).

## Doing only what was asked

**4. "Stop everything" left work running.** Came back.
What went wrong: background jobs, draft writers or the menu's Stop All kept going, or did not say how to resume.
Fix: one stop that reaches every kind of background work, and says how to start again.
Stops it: `test_stop_everything_cancels_running_jobs` (p1), `test_stop_everything_stops_draft_writers` (p2),
`test_no_drafting_after_stop_everything` (p3), `test_menu_stop_all_ends_jobs` (p2), `test_resume_is_announced` (p19).

**5. Browser tabs: closing one that was not Jarvis's.** Came back, and fixes undid each other.
What went wrong: tabs were matched by position, by an address prefix or by a page that later changed, so his own
tabs were closed, or Jarvis's were left open.
Fix: a tab is Jarvis's only if Jarvis opened it and it still shows the same page; in doubt, leave it open.
Stops it: `test_tab_cleanup_matches_the_exact_address_only` (p1), `test_shifted_tab_of_another_host_is_not_closed` (p6),
`test_identity_tab_must_still_show_the_same_address` (p7), `test_no_prefix_search` (p9),
`test_his_own_new_tab_is_not_learned` (p10), `test_safari_home_page_not_closed_by_position` (p16),
`test_screen_read_closes_its_own_tab` (c20).

**6. Mail replies going to the wrong mail, or drafted twice.** Came back.
What went wrong: mails were keyed by fields that two mails can share, and changing the key format made old mails
look new.
Fix: a key that tells every mail apart (with a fallback when there is no message id), and a one-time migration
of old keys that keeps what changed meanwhile.
Stops it: `test_away_keys_tell_two_mails_apart` (p3), `test_mail_handled_under_the_old_key_is_not_drafted_again` (p4),
`test_migration_does_not_swallow_a_second_mail` (p9), `test_reply_to_a_gone_mail_is_not_sent_elsewhere` (p11),
`test_mails_without_message_id_are_told_apart` (p19), `test_mail_without_id_handled_before_is_not_drafted_again` (c20).

**7. Local mode sending things to the cloud.** Fixed once, held.
What went wrong: talk was sent to the cloud for learning, or a local job fell back to the cloud.
Fix: local means local, for every part, including fallbacks.
Stops it: `test_local_mode_does_not_send_the_talk_to_the_cloud_for_learning` (p1),
`test_background_job_on_the_local_model_never_falls_back_to_the_cloud` (p1).

## Reading what the user said

**8. Dates read wrongly.** Came back.
What went wrong: "Tuesday", "Sat", "before Friday" said on a Friday, 29 February, a time already past today,
or numbers that are not dates.
Fix: one date reader with a test for each case; the same weekday means today unless "next" is said.
Stops it: `test_tuesday_and_thursday_due_dates_are_understood` (p1), `test_a_time_already_past_today_is_tomorrow` (p1),
`test_leap_day_due_date_finds_the_next_leap_year` (p2), `test_numbers_and_nouns_are_not_dates` (p3),
`test_before_friday_on_friday_is_not_today` (p9), `test_for_sat_to_keeps_the_sat` (c20),
`test_capitalised_short_day_names_give_a_date` (gem).

**9. Task titles cut or kept wrong words.** Came back.
What went wrong: "create a task to …", "for", "to" and list words were dropped or kept in the wrong places.
Fix: strip only the command words around the title, and ask when no title is left.
Stops it: `test_create_a_task_to_drops_the_to` (p3), `test_task_titles_drop_list_words` (p4),
`test_title_starting_with_list_words_is_kept` (p5), `test_task_title_keeps_meaningful_for_and_to` (p8),
`test_task_with_only_a_date_asks_for_a_title` (p9), `test_task_for_a_date_to_do_something` (p19).

**10. Word matching too loose or too strict.** Came back.
What went wrong: "urgent" matched inside other words; plurals and word forms were missed.
Fix: whole-word matching with one shared stemmer.
Stops it: `test_urgent_words_match_whole_words_only` (p1), `test_inflected_urgent_words_count` (p11),
`test_stem_only_folds_plurals` (p11), `test_es_plurals_match` (p12), `test_ics_and_ews_plurals` (p15).

## When something fails

**11. Failover and timeouts.** Came back.
What went wrong: the next server was skipped or repeated, a server's own timeout stopped the whole answer, or a
step that already changed something was done again elsewhere.
Fix: a failed or read-only step moves to the next server; a step that changed something never repeats.
Stops it: `test_failover_skips_the_server_already_tried` (p2), `test_job_that_did_steps_is_not_repeated_elsewhere` (p2),
`test_failed_or_read_only_steps_do_not_block_the_next_server` (p8), `test_server_timeout_tries_the_next_server` (c20),
`test_the_jobs_own_time_limit_still_stops_it` (c20).

**12. Job time limits counted the wrong time.** Came back.
What went wrong: waiting for his yes used up the job's time, or work finished at the limit lost its report.
Fix: waiting for an approval pauses the clock.
Stops it: `test_approval_wait_does_not_count_against_the_job` (p3), `test_pending_approval_does_not_use_up_the_job_time` (p4),
`test_work_done_at_the_limit_keeps_its_report` (p17).

**13. Learned routines half-failing.** Came back.
What went wrong: a routine that failed partway was logged as done, forgotten, or kept without saying so.
Fix: check every step before running, and say exactly what happened.
Stops it: `test_learned_routine_failing_partway_says_what_happened` (p3), `test_partial_routine_is_not_logged_as_done` (p4),
`test_routine_checks_every_step_before_running` (p7), `test_partial_routine_kept_is_not_called_forgotten` (p19).

**14. Two settings changes racing.** Came back.
What went wrong: a dashboard click and a voice command switched the brain or voice at the same time, and the
older one won, or a failed switch was counted.
Fix: the latest explicit choice wins, and only a switch that worked is counted.
Stops it: `test_later_provider_click_wins` (p8), `test_voice_switch_during_dashboard_check_wins` (p12),
`test_internet_back_keeps_his_local_choice` (p15), `test_failed_switch_is_not_counted` (p17).

## Code hygiene

**15. Dead code and unused lists.** Came back.
Fix: removed; a test keeps them out.
Stops it: `test_no_dead_helpers` (p5), `test_no_unused_spoken_prefixes` (p18).

**16. Mistakes a machine can catch.** Bare `except`, `time.sleep` in async code, undefined names, `shell=True`,
mutable defaults, a duplicate item in a set. Stops it: the 26 rules in [ruff.toml](../ruff.toml), run by CI on
every pull request.
