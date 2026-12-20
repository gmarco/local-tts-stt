# Local Voice

Vollständig lokaler Sprachdienst für ESP32-S3, Node-RED und K3s.
Der aktuelle Stand testet Vosk (Deutsch) und Piper (Thorsten Low) in einem Container.
Es gibt noch keine MQTT-Geräteaktionen und kein Wake Word im Testclient.

## Projektstruktur

- `server/`: Sprachdienst und Python-Abhängigkeiten
- `client/`: Linux-PC als ESP32-Ersatz für Mikrofon/Lautsprecher
- `deploy/k8s/deployment.yaml`: Deployment, ClusterIP-Service, Egress-NetworkPolicy
- `tests/smoke.py`: echter Offline-Smoke-Test im Container
- `.github/workflows/container.yml`: Build, Test, GHCR-Publish bei jedem Push

## GitHub

Die Dateien einschließlich des versteckten Ordners .github in ein Git-Repository kopieren.
Beispiel für ein leeres GitHub-Repo:

    git init -b main
    git add .
    git commit -m "Initial local voice service"
    git remote add origin https://github.com/USERNAME/REPO.git
    git push -u origin main

Bei jedem Push wird ein linux/amd64-Image gebaut und offline getestet.
Erst bei erfolgreichem Smoke-Test wird das Image als

    ghcr.io/username/repo:2026-12-20_16-30-45Z-r42-a1

veröffentlicht (UTC-Zeitpunkt der Veröffentlichung, Workflow-Run und Versuch).
Die Commit-SHA bleibt im OCI-Label org.opencontainers.image.revision erhalten.
Auf dem Default-Branch (z.B. main) zusätzlich als :latest.
Der Workflow verwendet das automatisch verfügbare GITHUB_TOKEN mit packages:write.
Kein eigenes CI-Secret notwendig. GitHub Actions muss erlaubt sein.
Das Image enthält die öffentlich verfügbaren Sprachmodelle, keine privaten Audiodaten.
Die Modell-Downloads und die Python-Installation benötigen Internet nur beim Image-Build.

Wenn dein Cluster ARM64 verwendet, muss der Workflow entsprechend umgestellt werden.
Die vorhandene Version veröffentlicht absichtlich nur amd64 und hält den Build einfach.
GHCR-Sichtbarkeit prüfen: Neue Packages können privat sein, auch wenn das Repository öffentlich ist.
Bei einem privaten Package Zugriff für den Cluster über einen leseberechtigten Token einrichten.
Token nie in Git speichern.

## K3s

In deploy/k8s/deployment.yaml den Image-Namen ersetzen:

    image: ghcr.io/username/repo:latest

Für GitOps produktiv besser einen konkreten Zeitstempel-Tag (oder Digest) verwenden.
Bei privaten Images vor dem Apply ein Registry-Secret im Ziel-Namespace anlegen:

    read -rs GHCR_TOKEN
    kubectl create secret docker-registry ghcr \
      --docker-server=ghcr.io \
      --docker-username=USERNAME \
      --docker-password="$GHCR_TOKEN"
    unset GHCR_TOKEN

Der Token ist ein GitHub PAT (classic) mit read:packages und Package-Zugriff.
Für private Images zusätzlich in spec.template.spec des Deployments eintragen:

    imagePullSecrets:
      - name: ghcr

Deployment:

    kubectl apply -f deploy/k8s/deployment.yaml
    kubectl rollout status deployment/local-voice --timeout=300s
    kubectl logs deployment/local-voice

Bei latest nach einem neuen Build manuell neu starten:

    kubectl rollout restart deployment/local-voice

Ein Image-Push löst absichtlich keinen automatischen Cluster-Rollout aus.
Bei einem neuen Zeitstempel-Tag genügt das Ändern der Image-Referenz und erneutes Apply
bzw. später eine GitOps-Synchronisierung.

Der ClusterIP-Service ist nicht öffentlich zugänglich.
Die Egress-NetworkPolicy sperrt ausgehende Pod-Verbindungen, soweit die CNI
sie durchsetzt. Das Image wird durch den Node von GHCR bezogen, nicht durch den Pod.
Keine Datenübertragung an GitHub während der Sprachverarbeitung.

## Node-RED-Anbindung

Im Deployment wird NODE_RED_URL gesetzt. Standard: `http://nodered:1880/voice/command`
(Service nodered im gleichen Namespace). Bei abweichendem Namen, Port oder Namespace
die URL entsprechend anpassen. Die URL wird vom Voice-Service mit dem vorherigen
Node-RED-Integrationspatch ausgewertet. Leerer Wert deaktiviert den Push.

Die bestehende Egress-NetworkPolicy blockiert die Verbindung, sofern sie durchgesetzt
wird. Ergänze eine gezielte Freigabe für Node-RED-Pods und Cluster-DNS anhand deiner
tatsächlichen Namespace- und Pod-Labels; kein Egress ins Internet erforderlich.

## Test auf Linux-PC

In einem Terminal mit kubectl-Zugriff auf den Cluster:

    kubectl port-forward svc/local-voice 8080:8080

Alternativ auf dem K3s-Server den Port-Forward ausführen und am PC zusätzlich
einen SSH-Tunnel mit `ssh -N -L 8080:127.0.0.1:8080 USER@SERVER` öffnen.

In einem zweiten Terminal:

    sudo apt install python3-venv libportaudio2 alsa-utils
    python3 -m venv .venv
    source .venv/bin/activate
    pip install -r client/requirements.txt
    python client/client.py --list
    python client/client.py --say "Hallo, der lokale Sprachassistent ist bereit."
    python client/client.py

Enter startet fünf Sekunden Aufnahme; danach wird der erkannte Text vorgelesen.
Der PC muss 16 kHz Mono-Aufnahme unterstützen.
Bei Bedarf Audio-Gerätenummern mit --input bzw. --output angeben.

Reiner API-Test:

    curl -fsS http://127.0.0.1:8080/health
    curl -fsS -H 'Content-Type: application/json' \
        -d '{"text":"Hallo Welt."}' http://127.0.0.1:8080/tts -o test.wav
    aplay test.wav

Schnittstellen:
- GET /health
- WS /stt: PCM16LE, 16 kHz, Mono, binäre Frames; {"eof":1} beendet Erkennung
- POST /tts: JSON {"text":"..."} → WAV

Die API ist noch ohne Authentifizierung und nur für einen vertrauenswürdigen
internen Zugriff vorgesehen. Keine Audioablage; kein Home Assistant.
Die Resource-Werte im Manifest sind Startwerte, keine gemessenen Verbräuche.

## Nächste Schritte

1. Vosk/Piper aus dem laufenden K3s-Pod testen.
2. MQTT und Node-RED anbinden.
3. ESP32-S3-Firmware und lokales Wake Word entwickeln.
