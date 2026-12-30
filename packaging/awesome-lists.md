# Curated lists on GitHub

For the owner of the project. **Nothing here has been sent.** Each list belongs to other people: open one pull request at a time, from your own
account, say that you make yamlboard, and take a no for an answer.

The rules were read in each repository on 2026-12-30. Read them again before you send: they change. That day yamlboard had 2 stars, its
repository was opened on 2026-10-02 and its first release, 1.0.0, came out on 2026-10-05.

| List | Alive? | Do we meet its rules today? | Send it? |
|---|---|---|---|
| [awesome-duckdb](#awesome-duckdb) | Yes, commit of 2026-12-28 | Yes | **Now** |
| [awesome-dbt](#awesome-dbt) | Yes, commit of 2026-11-25 | Yes | **Now** |
| [awesome-analytics](#awesome-analytics-the-bi-list) | Yes, commit of 2026-12-25 | It has no written rule | **Now** |
| [awesome-selfhosted](#awesome-selfhosted) | Yes, commit of 2026-12-30 | No: too young until 2027-02-05 | After that day, **written by you** |
| [awesome-python](#awesome-python) | Yes, commit of 2026-12-31 | No: it wants well-known tools | Not before yamlboard is widely used |
| [awesome-streamlit](#awesome-streamlit) | No, last commit on 2022-08-28 | It has no rule on age or stars | No: nobody seems to merge there |

None of them asks for a number of stars.

## awesome-duckdb

[davidgasquez/awesome-duckdb](https://github.com/davidgasquez/awesome-duckdb), rules in its
[CONTRIBUTING.md](https://github.com/davidgasquez/awesome-duckdb/blob/main/CONTRIBUTING.md): not listed yet, the most specific section, the
project's own address, a factual description that says how it relates to DuckDB, no advertising, and you say that the project is yours.

- **File:** `README.md`
- **Place:** *Tools Powered by DuckDB*, *Business Intelligence & Dashboards*, *Free & Open Source*, **at the bottom** of that group

```markdown
- [yamlboard](https://github.com/JeanMichelDurand/yamlboard) - Self-hosted board for SQL reports written as YAML files. Uses DuckDB to query database files, CSV, Parquet and JSON, and to join the results of several databases in one report.
```

## awesome-dbt

[Hiflylabs/awesome-dbt](https://github.com/Hiflylabs/awesome-dbt), rules in its
[contributing.md](https://github.com/Hiflylabs/awesome-dbt/blob/main/contributing.md): a real dbt integration, the most specific section, one or
two plain sentences that start with a capital, end with a period and do not repeat the name. You say that the project is yours. A robot
checks the place and the format. Ours is `yamlboard dbt`, which reads `manifest.json`, and the reports on dbt runs.

- **File:** `README.md`
- **Place:** *BI & Semantic Layer*, **at the top** of the section: the newest comes first

```markdown
- [yamlboard](https://github.com/JeanMichelDurand/yamlboard) - Drafts a YAML report per dbt model from `manifest.json`, which readers filter and pivot on a self-hosted board. Ready-made reports show failed runs and slow models.
```

## awesome-analytics (the BI list)

[oxnr/awesome-analytics](https://github.com/oxnr/awesome-analytics) is the living list closest to BI: Metabase, Superset, Redash and Bruin's DAC are in it.
[awesome-business-intelligence](https://github.com/thenaturalist/awesome-business-intelligence) fits better by its name, but its last commit is of 2024-06-27.
Its README says that contributions are welcome and gives no other rule. The entries end with their licence, language and hosting.

- **File:** `README.md`
- **Place:** *Analytics dashboards*, at the bottom, where the recent ones are

```markdown
* [yamlboard](https://jeanmicheldurand.github.io/yamlboard/docs/) - SQL reports written as YAML files, which readers filter, group and pivot on the fields each report allows, with sign-in and row-level security. ([Demo](https://jeanmicheldurand.github.io/yamlboard/), [Source Code](https://github.com/JeanMichelDurand/yamlboard)) `MIT` `Python` `Self-Hosted`
```

## awesome-selfhosted

Entries go to [awesome-selfhosted-data](https://github.com/awesome-selfhosted/awesome-selfhosted-data), one YAML file each.

**There is no entry here, on purpose.** Its [rules](https://github.com/awesome-selfhosted/awesome-selfhosted-data/blob/master/CONTRIBUTING.md) say that
"Machine/LLM-generated contributions are not allowed and will result in a ban", and ask AI agents not to write an entry that a person then sends as their own.
This file was written with an AI assistant. Write the entry yourself, from their
[template](https://github.com/awesome-selfhosted/awesome-selfhosted-data/blob/master/.github/ISSUE_TEMPLATE/addition.md), and tick yourself the box which says that a
human did it.

| What they ask | yamlboard |
|---|---|
| First released more than 4 months ago | **Not yet**: 1.0.0 is of 2026-10-05, so from 2027-02-06 |
| Actively maintained | Yes |
| Working installation instructions | Yes |
| A free licence | MIT |
| Works without writing application code | The reports are SQL and YAML, not code, but a maintainer could see it otherwise |
| Not a command-line or desktop program, not tied to one cloud | Yes: a web application |
| Not already in the lists that their form names | To check on the day |

## awesome-python

[vinta/awesome-python](https://github.com/vinta/awesome-python), rules in its
[CONTRIBUTING.md](https://github.com/vinta/awesome-python/blob/master/CONTRIBUTING.md). It is "a shortlist, not a catalog": at most three obvious choices and two
challengers per use, judged on PyPI downloads first. In *Data Visualization*, *Dashboards and Apps*, there are Streamlit, Dash and Gradio. A challenger must
show that its use is growing. We cannot show that today, and a new pull request soon after a closed one is refused as a duplicate.

- **File:** `README.md`
- **Place:** *Data Visualization*, *Dashboards and Apps*, last. The pull request's title is `Add yamlboard`

```markdown
  - [yamlboard](https://github.com/JeanMichelDurand/yamlboard) - Serves SQL reports written in YAML as a Streamlit dashboard.
```

## awesome-streamlit

[MarcSkovMadsen/awesome-streamlit](https://github.com/MarcSkovMadsen/awesome-streamlit), rules in its
[contributing.md](https://github.com/MarcSkovMadsen/awesome-streamlit/blob/master/contributing.md): one pull request per suggestion, with a useful title, at the bottom of its
category. The list has not moved since 2022. A post on Streamlit's own forum reaches more people.

- **File:** `README.md`
- **Place:** *Awesome Resources*, *App*, at the bottom

```markdown
- [yamlboard](https://github.com/JeanMichelDurand/yamlboard) (#App, #Code)
```
