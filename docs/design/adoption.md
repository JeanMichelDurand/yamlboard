# Adoption plan

How yamlboard gets from its first users to the target in the [roadmap](../../ROADMAP.md). The roadmap says what we
build; this page says how people find it, try it and stay.

## Where we start

Measured on 2026-12-24, one day after 1.6.0:

| What | Value | Source |
|---|---|---|
| GitHub stars, forks | 2, 0 | GitHub API |
| People who have contributed | 1 (plus a bot) | GitHub API |
| Issues opened by anyone | 0 | GitHub |
| GitHub community profile | 42% | GitHub API |
| PyPI downloads, last month | 355, of which 332 in the last day | pypistats.org |
| Companies known to use it | 0 | Nobody has told us |

The downloads are not a count of users: nearly all fall on the day five versions came out, and are
probably automated.
Website visits and repository traffic are unassessed.

## Who it is for first

A data or platform team of 2 to 20 people that keeps its SQL in Git, has readers who need to filter and group for
themselves, and does not want to run a large BI tool. Two clear cases: teams
that use dbt, and teams whose in-house Dash or Streamlit app has become hard to maintain. Both are served by 1.8.

What we tell them: **your SQL reports, reviewed like code, explored by anyone, with nothing they are not allowed to
see.**

## What we do at each milestone

| Milestone | Make it known | Make it easy |
|---|---|---|
| 1. Safe to try (1.7) | Post in the Streamlit forum and the DuckDB community; ask 5 people to try it while we watch | Fix what stopped those 5 people; answer each issue within 2 working days |
| 2. Useful every day (1.8) | "Alerts on your SQL, reviewed in Git"; "From a Dash app to YAML reports"; "Explore your dbt models in ten minutes"; Show HN with the lite demo | Guides for alerts, Dash, Plotly and dbt; `ADOPTERS.md` opens |
| 3. Replaces the reporting portal (1.10, 1.11) | A demo of full mode; the story of a company that switched, if it agrees | One Compose file that starts the board and its database |
| 4. Ready for production (1.11) | An article on running it on Kubernetes, with the load test | Upgrade notes in each release; issues marked for a first contribution |
| 5. Approved by security (1.12) | Publish the security guide; a talk at a Python or data meetup | Invite a regular contributor to become a maintainer |
| 6. Easy to adopt (1.13) | A migration story told by the company that did it | Migration guides from Metabase and Redash |

Show HN waits for 1.8: a launch gets one good try, and alerts, Plotly and dbt give visitors a
reason to stay.

## Rules

- No tracking in yamlboard to count users (Streamlit's own statistics go off by default in 1.7). We count what people choose to tell us, and public figures.
- No invented users, quotes, stars or reviews. A company's name appears only when that company adds it.
- When we post somewhere, we say that we make yamlboard.
- Comparisons link to the other tool's own documentation and say when it is the better choice.

## What we measure

At each release, add a row; do not rewrite the old ones.

| Date | Release | Stars | Outside contributors | Issues from outside | Companies in `ADOPTERS.md` |
|---|---|---|---|---|---|
| 2026-12-24 | 1.6.0 | 2 | 0 | 0 | 0 |
| 2026-12-30 | 1.13.0 | 2 | 0 | 0 | 0 |

On 2026-12-30 the GitHub community profile was at 100%, up from 42% on 2026-12-24.

If a milestone's features are out and its proof is not there after two more releases, we stop adding features and ask
the people who tried yamlboard and left.
