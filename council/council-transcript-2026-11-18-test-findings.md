# Council transcript, 2026-11-18 (second session: full-test findings)

## Original question
"Test out the entire tool, make sure it works as we want and report back your findings to the council", then "through the skill" (run the findings through the llm-council skill). The test report itself: https://claude.ai/artifact/DF5hJQZ5rmigwHRY9JpWMW

## Framed question
DECISION: A full test of the internal web tool "Assign me a SPOC" has just finished. Given the findings, is the tool ready for the planned closed pilot (3 to 5 real colleagues), what must be fixed first, and how should the owner decide the open design question below?

PROJECT: Internal employee service-request portal for a GRC team at an Egyptian telecom-style company. One developer/owner (also a working SPOC). FastAPI + SQLAlchemy + SQLite backend; React + TypeScript + Vite frontend. One request type (Firewall Access Request). Five server-enforced roles. 7-status workflow, 3-working-day SLA, reminders, auto-hold, kanban board, bulk assign, internal notes, search, weekly CXO report, KPIs. Real accounts exist in its database. It will hold firewall rules, IPs and GRC assessments.

PRIOR COUNCIL (same day) verdict: build nothing new; back up and git init; fix request IDs; add a test that open mode refuses outside APP_ENV=dev; ask the sponsor and InfoSec; click through every role; then a closed pilot of 3 to 5 people with real login on, written success and kill criteria, and non-sensitive data until InfoSec answers.

NEW EVIDENCE: 312/312 backend tests, 106/106 live API checks, 83/84 browser checks (the one miss was the test script's own reload dropping a pending file; a rerun passed). FINDING 1: 40 simultaneous submissions gave 21 HTTP 500s. FINDING 2: APP_ENV defaults to "dev" where there is no sign-in; a backend started with no env vars answered as the Manager. APP_ENV=production behaves correctly (401, dev endpoints 404, nothing seeded). The existing guard cannot catch the variable being forgotten. Not tested: real sign-in page in a browser (only 44 backend tests), forced password change, email/Teams, live scheduler, SLA at-risk warning, matrix import/bulk assign/auditor UI, Excel contents, accessibility, other browsers, real users. Smaller: superpay has no demand manager; phone required but accounts carry none; wizard files lost on reload (by design).

OPEN DESIGN QUESTION: Keep APP_ENV default dev, flip the default to production (dev opts in), or keep default plus a loud startup warning. Which findings block the pilot, and in what order to act.

CHAIRMAN'S VERIFIED FACT (added after the advisors answered, from the isolated backend's log): all 21 failures were `sqlite3.IntegrityError: UNIQUE constraint failed: service_requests.request_ref`. The cause is the request-ID counting race. They were not "database is locked" errors, and the UNIQUE constraint on `request_ref` already exists, so no schema change or migration is needed for the ID fix; it needs only a retry (or a counter).

## Anonymization map (revealed)
A = The Outsider, B = The Executor, C = The Contrarian, D = The Expansionist, E = The First Principles Thinker.

## Advisor responses (round 1)

### The Contrarian (Response C)
**Both findings block the pilot, and the tests missed the biggest risk.**

**Config: flip the default to production.** A loud warning fails exactly when the owner forgets, because the person who forgot the variable also won't read the log. Put `APP_ENV=dev` in a `dev.ps1` launcher so the cost is zero. Also refuse open mode on any non-loopback bind, and add a test that starts with an empty environment and expects 401. The current tests force `AUTH_MODE=local` in `conftest.py`, so they cannot see this failure. The `ChangeMe-2026` accounts matter too. Real accounts exist, so check whether any real person still has that password.

**ID race: fix it, but don't overrate it.** Five people rarely submit in the same instant and the 21 failures came from a synthetic burst. The real danger is what a 500 leaves behind. Are there orphaned uploads, a half-created project, or a lost draft? The same counting pattern probably generates `project_no`, and nobody tested that. Fix both with a unique constraint plus retry, then rerun the 40-way test and confirm the draft survives an error.

**Not tested: the pilot's own path.** The pilot runs with real login on, yet the sign-in page, forced password change, and cookie behaviour were tested only at the backend level. Is the cookie `Secure`? Is the tool served over plain HTTP on the internal network? Untested notifications are a quiet failure. If Teams and email silently do nothing, colleagues will conclude the tool is dead and the SLA reminders won't fire. Neither the live scheduler nor a restore from backup has been tried.

**Order:** 1. Flip the default, and add the empty-environment test. 2. Fix the ID and project-number race, then re-run the burst test. 3. Run the real login and password change in a browser under `APP_ENV=production`, ideally by someone other than the owner. 4. Restore a backup once. 5. Write the pilot's kill criteria.

InfoSec's answer on holding firewall data is still unresolved, and nothing in the test results changes that.

### The First Principles Thinker (Response E)
**You're asking the wrong question twice.**

**The env-var question.** "Which default?" is a symptom. The real problem is that one boolean, "is anyone checking credentials?", is controlled by an absent variable. Safety should never depend on remembering something. Your options differ only in who bears the cost of forgetting. Fail-open with a warning: the cost lands on real users, silently. Fail-closed: the cost is one line in your dev script, paid once.

Flip the default to production, and put `APP_ENV=dev` in a `dev.ps1` or the run command so you never type it. Open mode should also refuse to start unless the bind address is localhost. That blocks the failure that matters, a dev-mode server reachable by colleagues. This is under an hour of work, and a pilot with real accounts can't start without it. Do the check you owe anyway: confirm that production mode doesn't depend on the seeded `ChangeMe-2026` accounts.

**The race.** Finding 1 is less urgent than it looks. Pilot volume is 3 to 5 people, and 40 simultaneous submits is a stress test, not a pilot. The real defect is that the error is a 500 and the user may lose their draft. Fix it properly: a unique constraint plus retry, then verify the draft survives a failure. It blocks the pilot because "lost request" is exactly what kills trust in week one. It is a small fix, not a redesign.

**Order:** 1. Flip the default and refuse non-local open mode. 2. Add the unique constraint and retry on request IDs, then re-run the 40-submission test. 3. Test the real sign-in page, forced password change and the live scheduler in a browser. These are the paths the pilot depends on that nobody has actually exercised. 4. Run the pilot with non-sensitive data, as the prior council said.

The "superpay has no demand manager" and phone-field issues are configuration chores, not blockers.

**Biggest remaining unknown:** the InfoSec answer on whether a self-built tool may hold firewall data. All the test results in the world don't address it.

### The Expansionist (Response D)
Both findings block the pilot, and both are about an hour of work. Fix them in this order.

**1. Flip the default to production.** Make `APP_ENV=dev` an explicit opt-in, and put it in a `dev.ps1` launcher so the owner never has to type it. A loud warning is not enough, because nobody reads startup logs on the day they forget. A tool that fails closed by default is also what you show InfoSec. It turns "a developer built a firewall-data tool" into "secure by default, auditor role included, 106 live checks." That sentence is what gets the pilot approved and the data restriction lifted.

**2. Fix request IDs.** Add a unique constraint with retry. The 21 HTTP 500s out of 40 happen only when submissions collide at the same instant. Then turn the 40-way concurrent submission into a permanent regression test. Also verify the draft survives a 500. If it doesn't, fix that too, because a lost form on first contact kills trust faster than any bug.

**3. Keep the test rig.** The 312 tests, 106 API checks and 83 browser checks are an asset. Re-run them before every release, and the owner gets a pre-flight check no other one-person tool has.

**4. Pilot with real sign-in.** Run the sign-in page, forced password change and scheduler through the real path for the first time, with 3 to 5 people and non-sensitive data. Give "superpay" a demand manager first.

**What happens if this works better than expected.** The pilot's main output is not feedback on the form. It is the weekly CXO report and the SLA numbers, which are the first hard evidence of GRC throughput the sponsor has ever seen. Put that report in front of the sponsor in week two. The Firewall Access Request is also a template: the registry already supports new request types, so every other GRC intake (exceptions, assessments, audit evidence) is a form away. Prove this one type, then take the sponsor's budget to scale.

### The Outsider (Response A)
**Both findings block the pilot, and the order is clear.**

Read cold, this is the odd part. The tool's default setting is "no login, you are the Manager." The one path the pilot depends on, the real sign-in page, is the one thing nobody tested in a browser. The test suite passes, but the pilot users will go through the code that was tested least.

**Design question: flip the default to production.** A loud warning only helps if someone is watching the terminal, and "forgot the variable" means nobody is. The cost of flipping is one launcher script or one line in a local env file, and the owner pays it once. The cost of not flipping is a firewall-data portal that answers as Manager to anyone who reaches it. Also add the test the prior council asked for.

**Order:** 1. **Flip the default and add the test.** About an hour. Then check the real database: it holds real accounts that may still carry the shared `ChangeMe-2026` password. Rotate or force-change every one of them before anyone logs in. 2. **Fix request IDs.** Unique constraint and a retry; rerun the 40-simultaneous-submissions test and require zero 500s. Also test whether a user's form draft survives an error. 3. **Click through the real sign-in page once.** Login, forced password change and logout, on a fresh browser profile. This is the pilot's front door. 4. **Fix the dead ends a stranger would hit in minutes.** "superpay" can't be assigned to anyone, and phone is required but accounts carry none.

Everything else on the "not tested" list (email, Teams, keyboard use, other browsers) can wait for the pilot itself. Put those items in the pilot's written criteria and don't do them beforehand.

### The Executor (Response B)
**Verdict: not ready today, but ready after about half a day of work. Both findings block, and both are small.**

**Monday morning, in order:**

1. **Request IDs (about 1 to 2 hours).** Add a unique constraint on `request_id`. In the submit route, catch IntegrityError and retry with a fresh ID, 5 attempts. Better, use a counter row in `app_meta` incremented inside the same transaction. Then re-run the same 40-simultaneous-submission script. Pass means zero 500s and 40 unique IDs. That script already exists, so the proof is free.
2. **Draft survival (30 minutes).** Submit with the backend killed and see whether the form data survives. If it doesn't, show an error and keep the form state. Don't build anything more.
3. **APP_ENV default (30 minutes).** Flip the default to production. Dev then takes one line: a `start-dev.ps1` that sets `APP_ENV=dev` and launches uvicorn. A warning-only option fails because nobody reads logs, and the forgotten-variable case is the very failure being fixed. Also write the test the prior council asked for: with no env vars the app answers 401 and dev endpoints return 404.
4. **Pilot environment.** Set `APP_ENV=production` explicitly in the pilot start script. Reset the seeded dev accounts so none carry `ChangeMe-2026`. Create the 3 to 5 real accounts with forced password change.
5. **Smoke test the real sign-in page by hand, once.** Cover login, forced change, and logout. It is the only untested path the pilot depends on completely.

**Do not do now:** SMTP, Teams, keyboard and screen-reader audit, other browsers. Tell pilot users that notifications won't arrive and to check the board.

**Small items:** `superpay` with no demand manager means assign one, or don't put it in the pilot. Phone is required but accounts carry none, so make it optional or prefill it.

**The prior council's non-code gate still stands.** InfoSec has to answer before real firewall data goes in. Pilot with fake data until then.

## Peer reviews (round 2)

### Reviewer 1 (Contrarian lens)
1. Strongest: C. The only response that explains why the tests missed the open-mode bug (`conftest.py` forces `AUTH_MODE=local`). Asks about `project_no`, what a 500 leaves behind (orphaned uploads, half-created projects), the Secure cookie and plain HTTP, a backup restore, kill criteria, and a sign-in test by someone other than the owner. Weakness: calls the race "not that urgent".
2. Biggest blind spot: D. Drifts into selling the tool (sponsor budget, new request types, "secure by default gets you approved"), contradicting "build nothing new". Never checks for ChangeMe-2026 accounts, which A, B, C and E all do. Treats the scheduler as something the pilot tests.
3. All missed: the 500s may not be only the ID race (SQLite under 40 writers also throws "database is locked"; a unique constraint plus retry may not give zero 500s without WAL mode and a busy timeout). Adding the constraint touches the real database (backup, rehearsal, additive `migrate.py`; existing duplicates could break it). The one failed browser check was never examined. Network exposure: who can reach the host, HTTPS, `/api/dev/run-jobs`, whether the real backend still runs with `--reload`. The three docs need updating after the default flips.

### Reviewer 2 (First Principles lens)
1. Strongest: C. Looks past the two findings to the untested pilot path; explains why the tests could not see open mode; Secure cookie and plain HTTP; `project_no`; orphans; restore; kill criteria. E close behind for naming the root cause (safety depends on a variable being present).
2. Biggest blind spot: D. Treats the findings as an hour then drifts into sponsor strategy and new request types; never checks ChangeMe-2026, never asks about backup or restore, assumes the scheduler works; "gets the pilot approved" overreaches because InfoSec has not answered.
3. All missed: who can reach the server (a laptop, SQLite, `uvicorn --reload`; HTTPS and bind address); bus factor, no restore drill or rollback; "non-sensitive data" is only a rule on paper (nothing stops real IPs in free text); nobody has seen a user try it; success criteria (only C mentions kill criteria).

### Reviewer 3 (Expansionist lens)
1. Strongest: D. The only one that asks what the pilot could earn (CXO report and SLA numbers as budget evidence; "secure by default plus 106 live checks" as the InfoSec sentence), while covering the essential fixes.
2. Biggest blind spot: E. Purely defensive, no pilot success measure, waves off the race as a stress test and superpay/phone as chores, never checks ChangeMe-2026.
3. All missed: no baseline of how long requests take today (so pilot SLA and throughput numbers prove nothing); Excel/CXO output is untested yet D bets the sponsor pitch on it; nobody suggests packaging the 312/106/83 results and the fail-closed change as a one-page InfoSec submission; one-developer risk and how pilot users report problems.

### Reviewer 4 (Outsider lens)
1. Strongest: C. Only response explaining why the tests missed Finding 2; checks the pilot's real path (Secure cookie, plain HTTP, forced password change); asks what a 500 leaves behind; suspects `project_no`; restore; kill criteria. B runner-up.
2. Biggest blind spot: D. Treats the findings as an hour then pivots to sponsor budget; ignores ChangeMe-2026; praises the test rig though it missed Finding 2; lets the scheduler run for the first time in the pilot.
3. All missed: whether the open-mode build ever ran on a reachable network (if so, real accounts and data may be exposed); whether the 21 failures were duplicate IDs or SQLite lock errors; adding the constraint to the real database needs `ensure_schema` and a rehearsal; the one failed browser check; rollback or exit plan; who hosts and whether HTTPS.

### Reviewer 5 (Executor lens)
1. Strongest: B. The only one executable Monday as written; pass criteria (zero 500s and 40 unique IDs; no env vars gives 401 and dev endpoints 404); the `app_meta` counter avoids a schema change on a database holding real accounts; resets ChangeMe-2026; tells pilot users notifications won't arrive; keeps the InfoSec gate. C has sharper insights but is less sequenced.
2. Biggest blind spot: D. Never says "not ready"; lets the scheduler and sign-in run for the first time in the pilot; skips ChangeMe-2026 and the InfoSec gate. E a close second.
3. All missed: migration risk of a unique index on the real database (additive `ensure_schema`, backup, rehearsal; existing duplicates would fail the build); the 500s may not be ID collisions (nobody asked for the traces before choosing the fix); rollback and ownership; transport and exposure (HTTPS, who can reach the host).

## Chairman's verified check (made after the reviews)
The isolated backend log was searched for the real exceptions: 21 occurrences of `sqlite3.IntegrityError: UNIQUE constraint failed: service_requests.request_ref` and no other error type. Conclusion: ID collisions only, no lock contention, and the unique constraint already exists (so there is no migration and no existing-duplicate risk from the fix).

# Chairman verdict

## Where the Council Agrees

- **Flip the default to production.** All five advisors reject "keep default plus warning". A warning fails exactly when the owner forgets the variable, because nobody is watching the terminal. Dev becomes an explicit opt-in (`APP_ENV=dev` in a dev launcher script).
- **Both findings block the pilot, and both are small.** Each is roughly an hour of work. The risk is the pilot's own path, not the volume of fixes.
- **The real sign-in path has never been tested in a browser.** That means login, forced password change and logout, all under `APP_ENV=production`. The scheduler and the at-risk warning have never run live either. This must not happen for the first time in front of colleagues.
- **Check the real database for accounts still on `ChangeMe-2026`.** Reset them or force a change before anyone logs in.
- **The InfoSec gate stands.** Pilot data stays non-sensitive until InfoSec answers.
- **Email, Teams, other browsers and accessibility can wait.** Tell pilot users that notifications will not arrive.

## Where the Council Clashes

- **How urgent the ID race is.** Contrarian and First Principles call it a synthetic burst and say the real danger is what a 500 leaves behind: orphaned uploads, a half-created project, a lost draft. Executor and Expansionist treat it as a straight blocker. Both are right. Real traffic from 3 to 5 people rarely collides, but a lost request in week one kills trust.
- **Defence or upside.** Expansionist wants to use the CXO report and SLA numbers to win the sponsor over. Reviewers faulted this, because there is no baseline of how long requests take today and the Excel output is untested. Treat the pilot as a test, not a pitch.
- **Extra guardrails.** Contrarian and First Principles add "refuse open mode on any non-loopback bind". Others stop at flipping the default. The extra guard is cheap and covers the case where someone sets dev deliberately but exposes the host.

## Blind Spots the Council Caught

- **Why the tests missed Finding 2.** `conftest.py` forces `AUTH_MODE=local`, so no test ever starts with an empty environment. Add one that does and expects 401.
- **Lock or collision, and migration.** Settled. All 21 failures were `UNIQUE constraint failed: service_requests.request_ref`. The constraint already exists, so there is no schema change, no migration and no lock-contention problem. The fix is a retry on `IntegrityError` (a fresh ID, about 5 attempts) or an `app_meta` counter in the same transaction.
- **Same pattern elsewhere.** `project_no` is probably generated the same way and was never tested. Check it and include it in the fix.
- **Unverified exposure.** Nobody knows whether the open-mode build ever ran on a network others could reach. If it did, treat the real accounts as exposed and rotate them. Also confirm who can reach the pilot host, whether it uses HTTPS (or at least a Secure cookie), and that the real backend does not run with `--reload`.
- **No restore drill and no exit plan.** A backup that has never been restored is not a backup.
- **The "non-sensitive data" rule exists only on paper.** Nothing stops a user typing a real IP into a free-text field.
- **No pass criteria.** Without written success and kill criteria, and no baseline for how long requests take today, the pilot proves nothing.
- **Smaller items:** make phone optional or prefill it, give superpay a demand manager or leave it out of the pilot, and update the three docs after the default flips.

## The Recommendation

The tool is not ready today, but it is about half a day from ready. It does not need new features.

**Design question:** flip the default to production. Dev must be an explicit opt-in set in `start-dev.ps1`. Also make open mode refuse to start on a non-loopback bind. Do not choose "keep default plus warning".

**Blockers:** (1) the open-by-default `APP_ENV`, (2) the request-ID race, and (3) the untested real sign-in path. Not blockers but required before the pilot: the `ChangeMe-2026` accounts, a backup restore, and written kill criteria.

**Order:**
1. Flip the default. Add the empty-environment test (401, dev endpoints 404). Add the loopback guard.
2. Fix the ID race with a retry, then check `project_no` for the same pattern. Re-run the 40-way burst and expect zero 500s and 40 unique IDs. Keep it as a permanent regression test. Kill the backend mid-submit to confirm the draft and uploads survive a failed request.
3. Check the real database for `ChangeMe-2026` accounts and rotate or force-change them. Confirm the host's reachability and HTTPS.
4. Back up, restore once into a scratch copy, and confirm it works.
5. Click through the real sign-in page on a fresh browser profile under `APP_ENV=production`: login, forced change, logout. Ideally someone other than the owner does this. Also watch one scheduler tick live.
6. Fix the dead ends a stranger hits (superpay, phone). Write the success and kill criteria. Start the pilot with 3 to 5 people on fake data, with real login on, until InfoSec answers.

## The One Thing to Do First

Flip the `APP_ENV` default to production and add the test that starts with an empty environment and expects 401. This is the only finding where the tool can silently expose real accounts and data to anyone who reaches it. It takes under an hour and it unlocks the other steps. The ID race is a visible failure and can wait one hour.
