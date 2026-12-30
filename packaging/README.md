# Packages: conda-forge and winget

For the maintainer. PyPI, the GitHub release and the container image are made by `.github/workflows/release.yml`; the two here go
through other projects' repositories, by a pull request that a person opens. **Neither has been submitted yet.** Nothing in this
folder sends anything.

## Fill in a release

Once a release is out on GitHub and on PyPI, with its tag checked out:

```bash
git checkout v1.13.0
python packaging/make_packages.py --version 1.13.0
```

It downloads the source archive from PyPI and the Windows executable from GitHub, works out their sha256, and writes in
`packaging/out/` (git-ignored) a conda recipe and three winget manifests. With `--files FOLDER`, it reads the release's files there and
needs no network, as a CI job can after `gh release download`. `--only conda` or `--only winget` writes one of the two.

Compare the sha256 it prints with those of GitHub (the release page, or `gh release view v1.13.0 --json assets`) and of PyPI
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

## What was tried, on 1.10.0 (2026-12-30)

| | Tried | Not tried |
|---|---|---|
| conda | Built with rattler-build 0.82 on Linux; its tests passed; installed in a new environment with Python 3.13, where the board started; conda-forge's own linter had nothing to say but that it could not reach GitHub to check the maintainer's account | Windows and macOS; conda-forge's own build; the submission |
| winget | The three manifests are valid against Microsoft's schemas 1.10; the sha256 is the one that GitHub gives for the file | `winget validate` and `winget install`, which need Windows; the antivirus scan of the submission; the submission |
