# Modpacks

packwiz packs that Prism Launcher syncs each time the game starts.

## Playing

Import the pack's zip in Prism (Add Instance > Import) and press Launch. Mods download on the first launch, and later launches fetch only what changed.

| Pack | URL |
| --- | --- |
| walda2026 | https://ajk401.github.io/modpacks/walda2026/pack.toml |
| gotta go fast | https://ajk401.github.io/modpacks/gotta-go-fast/pack.toml |

## Server

Put `tools/packwiz-installer-bootstrap.jar` in the server folder and run this before the server starts:

    java -jar packwiz-installer-bootstrap.jar -g -s server https://ajk401.github.io/modpacks/walda2026/pack.toml

It skips client-only mods. The mod loader itself is not installed or updated by packwiz.

## Updating a pack

1. Change mods in the Prism instance named in `packs.json`.
2. Run `python sync.py`.
3. Commit and push. Players get the change on their next launch.

Jars that are not from Modrinth or CurseForge are published only if they are listed under `custom_jars`. Give each new build a new filename.

Mods listed under `exclude` stay in the Prism instance but are left out of the pack.

Configs matching `configs` are copied to new installs and never overwrite a file that already exists.

After changing the Minecraft or mod loader version, rebuild the zips with
`python sync.py --zips https://ajk401.github.io/modpacks` and have players change the version in Prism.
