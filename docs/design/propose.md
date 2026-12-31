# Propose a change from the board

Status: accepted, 2026-12-30, for yamlboard 1.16. Built for reports and dashboards (`forge.py`, `propose.py`, `propose_dialog.py`), not tried
on the real services. How to use it: `docs/how-to/propose.md`.

A person who does not use Git changes a report on the board and presses *Propose*. The board opens a pull request on
GitHub, or a merge request on GitLab. The team reviews it there, as any change. The board never merges.

## The smallest design

```bash
export YAMLBOARD_PROPOSE_TOKEN=...
yamlboard run reports --propose https://github.com/acme/bi --propose-folder reports
```

1. *Edit* reads the report's file from the repository's main branch, and keeps the commit it was read at.
2. The person changes it in today's dialog. The button is *Propose*, and asks why in a sentence.
3. The board checks the draft as `yamlboard validate` does, then makes a branch **from that commit**, puts the one file
   on it, and opens the request. The dialog shows its link.

As the branch starts from the commit that was read, nobody's change is written over: Git merges two changes to one file, or
shows the conflict in the review.

`--propose` and `--edit` do not go together: a board writes its folder, or proposes.

## The account

One account for the board, not one per person: these people often have no GitHub or GitLab account.

| | Account | Rights | Never |
|---|---|---|---|
| GitHub | A machine user's fine-grained token, on this repository only | *Contents*: write. *Pull requests*: write | *Workflows*, *Administration*, a classic token |
| GitLab | A project access token, role Developer. GitLab.com: Premium or Ultimate only, else a bot user's token | Scope `api`: no narrower one is known to open a merge request | Maintainer, a group's token |

- *Contents: write* can write to an unprotected main branch: neither service has a "branches only" right. **The main branch must
  be protected**, with a review required and no exception for this account. In addition, our code writes only to branches it has just
  made, named `yamlboard/…`, and has no call that merges.
- **The account opens the request, so the service does not know who proposed it.** Someone who can also approve on GitHub could
  approve their own change. The request says so; a team that minds asks for two approvals.
- The token is in the variable `YAMLBOARD_PROPOSE_TOKEN`. Never in a file, on the command line or in a log; error messages
  are cleaned of it.
- The repository's address is given when the board starts, not in the reports folder: a merged file must not be able to send the token
  to another server.

## Who may propose

| Board | Who | Test the SQL |
|---|---|---|
| With `access.yml` | The `editor` and `admin` profiles, signed in | **No** |
| Without | Whoever opens it: on this machine only, as `--edit` | Yes, as `--edit` |

- **No SQL runs from a draft on a shared board.** The board's database account reads more than the person may: one test
  query would go around the reports' rights and row-level security. The review and CI check the query.
- The person must be able to see the report on the board, **and** hold the rights named by the file on the main branch, which may be
  newer. Otherwise the answer is the same as for a report that does not exist. Both are checked again on *Propose*.
- A page in another application's frame never proposes.
- A mistake that names another report (an `id` in use) does not say whose it is: the `id` cannot be changed here.

## What can be proposed

Only the file of a report or a dashboard the board has loaded, found by the board, or a new file in `dashboards/`: nobody types a path. A
dashboard names only reports its author may see. The charts of others stay in the file, and the page says how many there are.

| Never | Why |
|---|---|
| `access.yml`, `datasources.yml`, `channels.yml`, `board.yml`, `theme.yml` | Who reads, which servers, where messages go |
| `snippets/` | One changes many reports, some of which the person may not see |
| Workflow files, `.gitlab-ci.yml`, any other file; a link; a new report, a renamed or deleted file | They run code, or are not a report |

A report's file can still do harm once merged. The request lists, above the person's words, which of these changed:
`rights`; `:reader_…` values removed from the SQL; `datasource` or `sources`; the SQL; `alerts` and who gets them; links.

**CI runs before the review.** `yamlboard check` runs the proposed SQL with CI's database account as soon as the request is open. The
guide will say it first: that account reads staging data only, or the job waits for an approval.

## What is written about the person

| | Private repository | Public, or not known |
|---|---|---|
| Commit author | The board's account | The same |
| In the request | Their display name | "Someone signed in to the board" |
| Email | Never, even when it stands in for the name | Never |

The request has a random number; the audit trail records it with the person, so an administrator can find who. The dialog says, before
sending, who will be able to read the request.

What people type is text, never commands: GitLab obeys a line such as `/merge`, and both services obey `[skip ci]`, `@name` and
`Closes #12`. Their words go in a code block in the request, and on one line in the commit, with those marks broken.

## When it goes wrong

The dialog stays open with everything typed, and the YAML tab always has the whole text to copy.

| Case | What the person reads |
|---|---|
| Someone else has a proposal open on this report | A link to it, on opening. They may still make theirs |
| The file changed on the main branch since it was opened | Proposed all the same; the review shows the conflict, if any |
| The file is not on the main branch (renamed, deleted) | On opening: it moved, ask who keeps the reports |
| The token is refused, or has expired | Tell the administrator; the log has the service's answer, without the token |
| The service does not answer, or asks to wait | Try again in N seconds. A second try continues the first: no second branch, no second request |
| The draft has a mistake | As today, in its tab |

## Addresses and limits

- `github.com` and `gitlab.com` are known. Elsewhere, `--propose-service github` (Enterprise Server, `/api/v3`) or `gitlab`
  (`/api/v4`). HTTPS only, certificates checked, redirects not followed: the token goes to that host alone.
- A proposal is about six calls, 10 seconds at most each. The board stops at 20 proposals an hour, and at 5 from one person, so that nobody
  floods the reviewers or uses them all up. These numbers are choices, not measurements; each replica counts its own.
- Opening the dialog is about four calls with the same token: the board stops at 200 openings and tries an hour, and at 30 from one person.
- A draft over 100,000 characters, or 20,000 values once its YAML aliases are replaced, is refused before it is loaded: a few lines of aliases can
  hold millions of values, and one draft would stop the board for everyone.
- What is wrong in a draft is said without what a shared snippet or source reads: calling one by a guessed name tells nothing of it.

Read in the services' documentation on 2026-12-30: the rights each call needs, GitLab.com's plans, its Developer role (creates merge
requests, pushes to unprotected branches only), closing words, `[skip ci]`, and GitHub's limit of about 80 new contents a minute and 500 an hour. The
warning about protection uses GitHub's `protected` and GitLab's `can_push`, which speaks of the token's own account. Not confirmed: the
address of GitHub Enterprise Cloud with data residency (`api.NAME.ghe.com`), and that GitLab leaves alone a command inside a code block: the person's
words also never start a line.

## Decisions

| | Question | Decided |
|---|---|---|
| 1 | One account for the board, or each person's own | One. A person's own can come later |
| 2 | A GitHub App instead of a token: short-lived, belongs to nobody, but a private key to sign with | A token first, an App on demand |
| 3 | Who may propose on a shared board | `editor` and `admin`; no new profile |
| 4 | Test the SQL on a shared board | No |
| 5 | The person's name in a private repository | Yes, never the email |
| 6 | New reports and dashboards | After reports work: a dashboard names reports its author may not see |
| 7 | Refuse to start when the main branch is not protected | Warn, at start and on the request: reading the rules may need more rights than the token should have |
