# Backend 1 integration

The browser does not call the ML backend directly. The existing AI application owns login and authorization:

```text
Frontend -> AI API gateway -> ML acquisition router -> acquisition database/worker
```

The AI gateway requires the existing `admin` role for every historical-acquisition request. It removes browser bearer/session credentials and sends `X-ML-Service-Key`, `X-ML-Actor-ID`, and `X-ML-Actor-Role` to the ML backend. The ML backend validates the service key with constant-time comparison and accepts only an `admin` actor context.

Configure the same long random value in both processes:

```text
AI backend .env: ML_SERVICE_KEY=<value>
ML backend .env: ML_SERVICE_KEY=<value>
```

The frontend already uses the gateway contract at `/api/historical-acquisition/...`; no second login system or direct ML browser URL is required. The ML service listens internally on `/v1/historical-acquisition/...`.
