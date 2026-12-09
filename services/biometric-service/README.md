# Biometric Service

Face check for guardian-based account recovery. Off unless `BIOMETRIC_ENABLED=true`; refuses to start in production
until a KVKK review and an independent PAD evaluation are referenced. Design, data handling and limits:
[docs/biometric-recovery.md](../../docs/biometric-recovery.md).

* Detection: OpenCV YuNet · Recognition: OpenCV SFace · Liveness: server-checked random head-pose challenge.
* Stores one AES-256-GCM encrypted template per consenting user; never stores frames.
* Issues short-lived, single-use, request-bound result tickets that only the recovery service accepts.

```powershell
docker build -t secure-ssi-biometric:dev services/biometric-service
docker run --rm --network none secure-ssi-biometric:dev python -m pytest -q
```

Model files are fetched at image build by `scripts/fetch_models.py` and refused unless their SHA-256 matches.
