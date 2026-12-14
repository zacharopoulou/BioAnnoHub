# MedCAT

MedCAT links mentions to UMLS or SNOMED CT concepts. BioAnnoHub calls it as a
service that runs on the user's computer in Docker (CogStack's MedCATservice image),
with a model pack the user downloads.

## Licences

- **UMLS packs** need a free [UMLS licence](https://uts.nlm.nih.gov/uts/signup-login) from NLM. 
- **SNOMED CT packs**: the UMLS licence covers them, free in SNOMED member
  countries and for research
- **The MedMentions demo pack** needs no licence, but it was trained on
  MedMentions, so its MedMentions scores are not fair.

Packs contain licensed content: they can't be committed or shared. BioAnnoHub
ships no pack; each user sets the path to their own in `.env`.

## Get a model pack

**Licensed packs (UMLS, SNOMED CT):** follow the model download link in the
[MedCAT README](https://github.com/CogStack/cogstack-nlp), sign in with your UMLS
account, fill in the form, and download the pack (e.g. UMLS Small). Put the `.zip`
in a folder outside the repository, e.g. `C:/medcat-models/`.

**MedMentions demo pack (no licence needed):** CogStack's public example files.
Download them into a `medmen` folder there:

```powershell
$base = "https://cogstack-medcat-example-models.s3.eu-west-2.amazonaws.com/medcat-example-models"
mkdir C:\medcat-models\medmen
Invoke-WebRequest "$base/cdb-medmen-v1.dat" -OutFile C:\medcat-models\medmen\cdb.dat
Invoke-WebRequest "$base/vocab.dat" -OutFile C:\medcat-models\medmen\vocab.dat
Invoke-WebRequest "$base/mc_status.zip" -OutFile C:\medcat-models\mc_status.zip
Expand-Archive C:\medcat-models\mc_status.zip C:\medcat-models\medmen
```


## Set up

Needs Docker Desktop with at least 8 GB of memory (Settings -> Resources)
and about 7 GB of disk.

1. Copy `.env.example` to `.env` and set `MEDCAT_MODELS_DIR` and `MEDCAT_MODEL_PACK`.
2. Older packs are MedCAT v1 and take up to an hour to load each time.
   Convert once (about 2.5 hours for UMLS Small; keep the computer awake), then set `MEDCAT_MODEL_PACK=<new name>`.
   Saving a large pack (e.g. UMLS Small) needs about 10 GB for Docker; on Windows set
   `memory=10GB` under `[wsl2]` in `%UserProfile%\.wslconfig`, then run `wsl --shutdown`.

   ```
   docker compose -f tools/medcat/docker-compose.yml run --rm medcat python -u /tools/convert_pack.py /cat/models/<pack>.zip <new name>
   ```

   Run it from the BioAnnoHub folder; on Windows use PowerShell (Git Bash rewrites the
   `/tools/...` path). `/cat/models` is `MEDCAT_MODELS_DIR` inside the container.
   The source can also be a folder with only `cdb.dat` / `vocab.dat`, e.g. the MedMentions demo:

   ```
   docker compose -f tools/medcat/docker-compose.yml run --rm medcat python -u /tools/convert_pack.py /cat/models/medmen medmen_v2
   ```

3. Start MedCAT. It is ready when `ps` shows `healthy`:

   ```
   docker compose -f tools/medcat/docker-compose.yml up -d
   docker compose -f tools/medcat/docker-compose.yml ps
   ```

Stop it with `down` instead of `up -d`; see its logs with `logs medcat`.

## Configure

```toml
[annotators.medcat]
endpoint = "http://localhost:5555"  # or MEDCAT_API_URL
min_acc = 0.3                       # drop matches below this confidence
timeout = 120                       # seconds per document
startup_timeout = 600               # seconds to wait for the model to load
```

The model pack name is saved in `results.json`, the run manifest and the HTML report.
