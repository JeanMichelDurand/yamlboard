# Packages: conda-forge, winget and SchemaStore

For the maintainer. PyPI, the GitHub release and the container image are made by `.github/workflows/release.yml`; the three here go
through other projects' repositories, by a pull request that a person opens. **None has been submitted yet.** Nothing in this
folder sends anything.

The curated lists on GitHub that could name yamlboard, their rules and our entries: [awesome-lists.md](awesome-lists.md).

## Fill in a release

Once a release is out on GitHub and on PyPI, with its tag checked out:

```bash
git checkout v1.16.0
python packaging/make_packages.py --version 1.16.0
```

It downloads the source archive from PyPI and the Windows executable from GitHub, works out their sha256, and writes in
`packaging/out/` (git-ignored) a conda recipe and three winget manifests. With `--files FOLDER`, it reads the release's files there and
needs no network, as a CI job can after `gh release download`. `--only conda` or `--only winget` writes one of the two.

Compare the sha256 it prints with those of GitHub (the release page, or `gh release view v1.16.0 --json assets`) and of PyPI
(the *Download files* page).

The recipe's dependencies are read from `pyproject.toml`, so they follow it.

## conda-forge: `conda install -c conda-forge yamlboard`

**The first version, by hand.** You need a GitHub account, which becomes the maintainer of the package: `recipe-maintainers` in
`packaging/conda/recipe.template.yaml` says `JeanMichelDurand`. Check that it is the right account before you submit.

1. Fill in the release, as above.
2. Build and test the package on your machine, with [rattler-build](https://rattler.build):

   ```bash
   conda create -n rb -c conda-forge rattler-build && conda activate rb
   rattler-build build --recipe packaging/out/conda/recipe.yaml -c conda-forge --variant python_min=3.10
   ```

   The recipe's tests import yamlboard on the oldest and the newest Python, run `pip check`, then `init`, `validate` and `check`.
3. Fork [conda-forge/staged-recipes](https://github.com/conda-forge/staged-recipes), and on a branch copy the file to
   `recipes/yamlboard/recipe.yaml`.
4. Open the pull request and go through its checklist. When its checks are green, ask for a review as the checklist says.
5. Once merged, conda-forge makes the repository `conda-forge/yamlboard-feedstock`, with you as its maintainer, and publishes.

**Later versions.** conda-forge's bot opens a pull request on the feedstock when PyPI has a new version. **It changes the version and
the sha256; look at the dependencies yourself**, comparing the recipe with a fresh `packaging/out/conda/recipe.yaml`. Merging
publishes.

If `requires-python` moves past conda-forge's oldest Python, add `python_min: "3.12"` (say) under `context` in the template; until then its
linter asks to leave it out.

## winget: `winget install JeanMichelDurand.yamlboard`

[winget/README.md](winget/README.md) has the steps, the test on Windows, and how `release.yml` opens the pull request for the later
versions once you set `WINGET_TOKEN` and `WINGET_SUBMIT`. The manifests are in
`packaging/out/winget/manifests/j/JeanMichelDurand/yamlboard/<version>/`.

## SchemaStore: completion in editors, with nothing to set up

Editors with the YAML Language Server read [SchemaStore](https://github.com/SchemaStore/schemastore)'s catalog to find the schema of a
file by its name. Once yamlboard is in it, a report named `sales.yamlboard.yml` gets completion with no comment in the file and no
setting. The board already loads such a file: it reads every `.yml` and `.yaml` of the folder.

`packaging/schemastore/catalog-entry.json` is the entry. **Only files named `*.yamlboard.yml` or `*.yamlboard.yaml` match.** `reports/*.yml` would
catch other tools' files, and SchemaStore refuses generic patterns. The other reports keep the comment or the setting of
`docs/how-to/editor.md`.

1. Open <https://jeanmicheldurand.github.io/yamlboard/docs/schema/report.json> in a browser: it must answer with the schema.
2. Fork the repository, and on a branch add the entry to the `schemas` list of `src/api/json/catalog.json`. Change nothing else: the schema
   stays on our site and follows each release. SchemaStore asks for test files only for the schemas it hosts itself.
3. There, run `npm ci`, then `node cli.js check`, and open the pull request.
4. Once it is merged, say in `docs/how-to/editor.md` that a report named `*.yamlboard.yml` needs nothing. Not before: it would not be true.

The address is then in other people's editors: do not move the schema without changing the entry first.

## What was tried, on 1.10.0 (2026-12-30)

| | Tried | Not tried |
|---|---|---|
| conda | Built with rattler-build 0.82 on Linux; its tests passed; installed in a new environment with Python 3.13, where the board started; conda-forge's own linter had nothing to say but that it could not reach GitHub to check the maintainer's account | Windows and macOS; conda-forge's own build; the submission |
| winget | The three manifests are valid against Microsoft's schemas 1.10; the sha256 is the one that GitHub gives for the file | `winget validate` and `winget install`, which need Windows; the antivirus scan of the submission; the submission |
| SchemaStore | The entry added to a copy of their catalog, valid against their schema of it; no other entry has its name or matches its files | `node cli.js check`; that the address answers, which the machine used could not reach; an editor; the submission |
