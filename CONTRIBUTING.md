# Contributing to Afterglow

Thanks for helping. The most useful things, in order:

1. **Tell us whether your keyboard works.** Use the
   [keyboard report form](https://github.com/eliasehmann/afterglow-komplete-kontrol/issues/new?template=keyboard-report.yml). The S49
   and S61 MK2 and all MK1 models are untested.
2. **Report problems** with the [bug form](https://github.com/eliasehmann/afterglow-komplete-kontrol/issues/new?template=bug.yml).
3. **Add a keyboard.** That's a JSON profile, not code:
   [docs/adding-a-device.md](docs/adding-a-device.md).
4. **Add a scene or fix something.** See below.

## Set up

```powershell
git clone https://github.com/eliasehmann/afterglow-komplete-kontrol.git
cd afterglow-komplete-kontrol
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[app,dev]"
python -m kkleds.app --dry-run      # the app without a keyboard
```

You don't need a keyboard for most work: `--dry-run` shows everything on the
drawing in the page, and the tests never touch hardware.

## Before you open a pull request

```powershell
ruff check .
pytest
```

- Keep a pull request to one change.
- Add or update a test when you change behaviour.
- Text the user sees is plain English: short sentences, no jargon.
- Say in the pull request whether you tried it on a real keyboard, and which.

## Where things are

[docs/development.md](docs/development.md) has the module map, the command
line and how the website version is built.

## Adding a scene

A scene is a class in `src/kkleds/scenes.py`: subclass `Scene`, implement
`sample()`, and add it to `SCENES`. It then appears in the app, on the website
and in `kkleds scene --list` by itself.

## Licence

By contributing you agree that your work is released under the
[MIT licence](LICENSE).
