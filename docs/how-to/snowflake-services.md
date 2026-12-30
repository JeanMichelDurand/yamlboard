---
title: "Snowpark Container Services: run the board in Snowflake"
description: "Host the yamlboard board in Snowpark Container Services with the Docker image: the image, the service specification, the connection, who can open it, and why not Streamlit in Snowflake."
---

# Run in Snowflake

!!! warning "Everyone who can open the service sees every report"
    yamlboard does not read who they are there: `rights` hide nothing. Restrict who may open the service, in Snowflake
    ([Sign-in and rights](#sign-in-and-rights)).

!!! warning "Never run on Snowflake"
    This page is written from Snowflake's documentation, read in December 2026. The start command, the port, the headers and
    what the driver makes of the datasource's URL were tried on a Linux machine with made-up values, never in an account. Report what
    you find on [GitHub](https://github.com/JeanMichelDurand/yamlboard/issues).

    **To check** marks what has not been compared with Snowflake's pages yet.

[Snowpark Container Services](https://docs.snowflake.com/en/developer-guide/snowpark-container-services/overview) runs a container
in your account, behind Snowflake's own sign-in: use yamlboard's [Docker image](docker.md). For *Streamlit in Snowflake*, see
[the end of the page](#streamlit-in-snowflake).

## The connection

```yaml
# reports/datasources.yml
sf: "snowflake://${SNOWFLAKE_HOST}:443/SALES/PUBLIC?account=${SNOWFLAKE_ACCOUNT}&authenticator=oauth&token=${file:/snowflake/session/token}&warehouse=REPORTING_WH"
```

No password. Snowflake gives the container both variables and a file with a token
([SQL execution](https://docs.snowflake.com/en/developer-guide/snowpark-container-services/spcs-execute-sql)). The token lasts an
hour at most and Snowflake rewrites the file every few minutes: yamlboard reads it again at each query, and connects anew when it
has changed. Keep `:443`: with a port, the driver takes the host as it is.

Queries run with the role that owns the service, for every reader: on data, give it `select` on the reports' tables and usage of the
warehouse, no more. To create the service it also needs the compute pool, the image repository and, for a public endpoint, the
privilege named below (**to check** against Snowflake's pages).

## The image

The reports go into an image of your own, made from yamlboard's:

```dockerfile
FROM ghcr.io/jeanmicheldurand/yamlboard:latest
COPY reports /reports
```

Name a version rather than `latest`. Snowflake only runs images from
[its own repositories](https://docs.snowflake.com/en/developer-guide/snowpark-container-services/specification-reference), built for
`linux/amd64` ([tutorial 1](https://docs.snowflake.com/en/developer-guide/snowpark-container-services/tutorials/tutorial-1)). **To check**: `linux/amd64`, and the commands of the two blocks below.

```sql
create image repository board_db.public.images;
show image repositories in schema board_db.public;   -- repository_url
```

```bash
docker build --platform linux/amd64 -t REPOSITORY_URL/board:1 .
docker login REGISTRY_HOST -u USER       # the host name at the start of repository_url
docker push REPOSITORY_URL/board:1
```

## The service

**To check**: the SQL commands of this section, and `args` in the specification.

```sql
create compute pool board_pool min_nodes = 1 max_nodes = 1 instance_family = CPU_X64_XS;
```

The specification:

```yaml
spec:
  containers:
    - name: board
      image: /board_db/public/images/board:1
      args:
        - run
        - /reports
        - --server.address=0.0.0.0
        - --browser.serverAddress=ADDRESS
      env:
        YAMLBOARD_LOG_DIR: "-"
      readinessProbe:
        port: 8501
        path: /_stcore/health
  endpoints:
    - name: board
      port: 8501
      public: true
```

```sql
create service board_db.public.board in compute pool board_pool from specification $$
-- the specification above
$$;
show endpoints in service board_db.public.board;                                            -- ingress_url
grant service role board_db.public.board!all_endpoints_usage to role report_readers;
```

- `ADDRESS` is the service's `ingress_url`, without `https://`. Streamlit refuses a browser whose address is not the one it is called
  by, and the page stays empty. You need the option if Snowflake's proxy changes the `Host` header; it does no harm otherwise. You
  know the address once the service exists: create it without the option, then `alter service … from specification` with it (**to check**).
- A public endpoint needs the privilege `BIND SERVICE ENDPOINT`
  ([networking](https://docs.snowflake.com/en/developer-guide/snowpark-container-services/service-network-communications)).
- `YAMLBOARD_LOG_DIR: "-"` sends the [run log](run-log.md#in-a-container-standard-output-only) to the service's own logs.
- The image runs as uid 10001. If the board says that it cannot read `/snowflake/session/token`, that is where to look.
- The compute pool is billed while it runs, whether anyone looks at the board or not (**to check**).

## Sign-in and rights

Snowflake sends a browser to its sign-in page first. Only users of the same account come in, and only with a role that has the
service role granted above
([working with services](https://docs.snowflake.com/en/developer-guide/snowpark-container-services/working-with-services)): give it to
the people who may see **all** the reports. For two audiences, make two services. A user signs out at `/sfc-endpoint/logout`.

Snowflake sends the user's name in the header `Sf-Context-Current-User`. **yamlboard ignores it.** Snowflake replaces what a browser
writes there, but says that the header is not signed and not to trust it on calls from inside the account, which do not
go through its proxy. What could replace it is [designed, not built](https://github.com/JeanMichelDurand/yamlboard/blob/main/docs/design/platform-identity.md). So, without `access.yml`:

- `rights` in a report hide nothing, and the sidebar says so;
- a report with [row-level security](../concepts/row-level-security.md) is not offered;
- the run log names no reader.

With `access.yml`, readers would sign in a second time with [your provider](../concepts/sign-in.md). The container must then reach that
provider, through an external access integration. Nobody has tried it behind Snowflake's proxy.

## What does not work there

- **Queries as the reader** (Snowflake's *caller's rights*): yamlboard does not use the token that they need.
- **Dashboards saved on the board.** The command above has no storage and no `--edit`, so there is no *Save*: readers download the
  dashboard's file, and you put it in your repository with the reports.
- **Datasources outside Snowflake**, unless an external access integration opens the way to them.

## Streamlit in Snowflake

**Not supported.** *Streamlit in Snowflake* runs one Streamlit file of yours, not a command. Its container runtime has a recent enough
Python (3.11) and Streamlit ([runtimes](https://docs.snowflake.com/en/developer-guide/streamlit/app-development/runtime-environments)), and
draws the custom components that the board uses; its warehouse runtime does not. What stands in the way:

- `yamlboard run` prepares the board, and nothing runs it there. There is no documented entry file to call instead.
- Most of Streamlit's `[server]` and `[browser]` options are
  [not supported](https://docs.snowflake.com/en/developer-guide/streamlit/limitations).
- Snowflake expects an app to use its own connection, `st.connection("snowflake")`; yamlboard opens its own from
  `datasources.yml`.
- `access.yml` asks for a sign-in provider: it does not take the user that Snowflake gives in
  [`st.user`](https://docs.snowflake.com/en/developer-guide/streamlit/app-development/personalization).

Use the service above.
