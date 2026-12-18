# WUDA-2026

Aplikacja ankiet (Django „polls”) przygotowana do uruchamiania w warunkach produkcyjnych.

## Etap 1 – CI/CD i Docker

### Co zmieniliśmy w aplikacji
| Było (narzędzia deweloperskie) | Jest (produkcja) |
|---|---|
| `manage.py runserver` | **Gunicorn** – produkcyjny serwer WSGI |
| SQLite | **PostgreSQL** (SQLite tylko jako fallback lokalny, gdy brak `POSTGRES_HOST`) |
| Pliki statyczne serwowane przez Django w trybie DEBUG | **WhiteNoise** + `collectstatic` w trakcie budowy obrazu |
| `SECRET_KEY` i `DEBUG=True` wpisane w kod | Konfiguracja przez **zmienne środowiskowe** (`DEBUG` domyślnie wyłączony) |
| Django 2.0 | Django 5.2 LTS (poprawione przestarzałe API w testach) |

### Potok CI/CD (GitHub Actions)
```mermaid
flowchart LR
    A[push / PR] --> B[Lint - ruff]
    B --> C["Testy na PostgreSQL"]
    C --> S["Snyk Security Scan"]
    S --> D[Build obrazu Docker]
    D -->|tylko master / tag| E[(GHCR)]
```
Obraz: `ghcr.io/mateusznowacki/wuda-2026` (tagi `latest`, `sha-<commit>`, `vX.Y.Z`).

### Uruchomienie lokalne
```bash
cp .env.example .env              # opcjonalnie, uzupełnij wartości
docker compose up -d --build      # aplikacja + PostgreSQL
# http://localhost:8000/polls/
docker compose exec web python manage.py createsuperuser
```

### Zmienne środowiskowe
| Zmienna | Opis |
|---|---|
| `DJANGO_SECRET_KEY` | Klucz kryptograficzny (wymagany gdy `DEBUG` wyłączony) |
| `DJANGO_DEBUG` | `true` tylko lokalnie, domyślnie `false` |
| `DJANGO_ALLOWED_HOSTS` | Lista domen oddzielona przecinkami |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | Zaufane originy (np. `https://polls.example.com`) |
| `POSTGRES_HOST/PORT/DB/USER/PASSWORD` | Połączenie z bazą PostgreSQL |
| `GUNICORN_WORKERS` | Liczba procesów Gunicorna (domyślnie 2) |
| `DJANGO_RUN_MIGRATIONS` | `true` – migracje przy starcie kontenera |

## Etap 2 – Helm Chart

Uruchomiliśmy lokalny klaster Kubernetes w Docker Desktop i zarządzaliśmy nim za pomocą `kubectl`. Przygotowaliśmy chart Helm aplikacji w katalogu `helm/polls`, a obraz pobraliśmy z GitHub Container Registry. Zainstalowaliśmy Ingress Controler - Traefik i wdrożyliśmy aplikację na klastrze za pomocą przygotowanego chartu.

Sprawdzenie posiadania wymaganych narzędzi:
```powershell
docker version
kubectl version --client
helm version
kubectl get nodes
```

Instalacja Ingress Controler - Traefik:

```powershell
helm repo add traefik https://traefik.github.io/charts
helm repo update
helm upgrade --install traefik traefik/traefik --namespace traefik --create-namespace
```

### Wdrożenie
Wdrożyliśmy Helm chart `helm/polls` na klastrze Kubernetes. Uruchamia on aplikację Django i bazę PostgreSQL. Zmienne środowiskowe skonfigurowaliśmy w `values.yaml`, a trwałość danych bazy zapewnia PVC. Klucz Django i hasło do bazy umieściliśmy w Kubernetes Secret `polls-secrets` w namespace `polls`, ich wartości nie są zapisane w repozytorium. Ruch do aplikacji kieruje Ingress obsługiwany przez Traefik.

#### Przygotowanie namespace i Secret

```powershell
kubectl create namespace polls
kubectl create secret generic polls-secrets -n polls --from-literal=DJANGO_SECRET_KEY="WLASNY_KLUCZ" --from-literal=POSTGRES_PASSWORD="WLASNE_HASLO"
```

#### Sprawdzenie i wdrożenie

```powershell
helm lint .\helm\polls
helm upgrade --install polls .\helm\polls --namespace polls
kubectl get pods,services,pvc,ingress -n polls
```

#### Test dostępu

```powershell
kubectl port-forward -n traefik svc/traefik 8081:80
```

Otwórz http://localhost:8081/polls/.

## Monitoring

### Architektura i uruchomienie

Aplikacja jest zinstrumentowana przy użyciu **OpenTelemetry** (`mysite/telemetry.py`, inicjalizacja w hooku `post_fork` w `gunicorn.conf.py`). Trace'y i metryki są wysyłane po OTLP gRPC do **OpenTelemetry Collectora** (z procesorami `memory_limiter` i `batch`), który przekazuje trace'y do **Jaegera**, a metryki do **Prometheusa**. Wizualizację zapewnia **Grafana** z automatycznie ładowanym dashboardem (`monitoring/grafana/`).

1. Przygotowanie pliku środowiskowego dla stosu monitoringu (ustaw `GRAFANA_ADMIN_PASSWORD`):
```bash
cp monitoring/.env.example monitoring/.env
```

2. Uruchomienie całego stosu monitoringu wraz z aplikacją i bazą PostgreSQL:
```bash
cd monitoring && docker compose up -d --build
```

3. Opcjonalny smoke test samego stosu monitoringu (wysyła syntetyczne dane serwisu `smoke-test`):
```bash
cd monitoring
docker compose --profile smoke run --rm telemetrygen-traces
docker compose --profile smoke run --rm telemetrygen-metrics
```

4. Generowanie ruchu testowego (lista pytań, poprawne głosy, głosy bez wyboru odpowiedzi, żądania `404`):
```bash
./monitoring/generate_traffic.sh
```

#### Adresy usług
| Usługa | Adres |
|---|---|
| Aplikacja Polls | `http://localhost:8000/polls/` |
| Grafana | `http://localhost:3000` |
| Prometheus | `http://localhost:9090` |
| Jaeger | `http://localhost:16686` |
| OpenTelemetry Collector (OTLP gRPC / HTTP) | `localhost:4317` / `localhost:4318` |
| Mailpit (powiadomienia e-mail z alertów) | `http://localhost:8026` |

### Własne metryki i telemetria

| Nazwa metryki (OTel) | Typ | Jednostka | Nazwa w Prometheusie | Co mierzy i po co |
|---|---|---|---|---|
| `polls.votes` | `Counter` | `{vote}` | `polls_votes_total` | Liczba oddanych głosów (z atrybutem `question_id`) — do śledzenia zaangażowania użytkowników i popularności pytań |
| `polls.vote.errors` | `Counter` | `{error}` | `polls_vote_errors_total` | Liczba nieudanych prób głosowania (brak wybranej odpowiedzi) — do wykrywania problemów UX lub błędów formularza |
| `polls.vote.duration` | `Histogram` | `s` | `polls_vote_duration_seconds_*` | Czas obsługi widoku głosowania — do monitorowania opóźnień (np. `p95`) operacji zapisu głosu |
| `polls.questions` | `ObservableGauge` | `{question}` | `polls_questions` | Aktualna liczba pytań w bazie danych — do monitorowania stanu zasobów aplikacji |

- **Własny span `vote.save`**: tworzony w widoku `vote` (`polls/views.py`) wokół zapisu głosu w bazie danych. Jest zagnieżdżony pod automatycznym spanem HTTP `POST polls/<int:question_id>/vote/` i zawiera atrybuty `poll.question_id` oraz `poll.choice_id`.
- **Korelacja logów**: logi aplikacji trafiają na `stdout` wraz z polami `trace_id` oraz `span_id` (wstrzykiwanymi przez `LoggingInstrumentor` i filtr `OtelContextFilter`), co pozwala odnaleźć konkretny trace w Jaegerze bezpośrednio na podstawie wpisu w logach.

### Alerty w Grafanie

Reguły alertów i kanał powiadomień są ładowane automatycznie z `monitoring/grafana/alerting/` (wysyłka e-mail przez lokalny serwer SMTP **Mailpit** dostępny pod `http://localhost:8026`, bez przechowywania sekretów w repozytorium):

| Alert | Warunek | Severity |
|---|---|---|
| **Aplikacja Polls nie działa** (`polls-app-down`) | Brak danych (`polls_questions`) z serwisu `polls` przez > 2 min | `critical` |
| **Wysoki odsetek błędów 5xx (> 5%)** (`polls-high-5xx-rate`) | Odsetek odpowiedzi HTTP `5xx` > 5% przez 5 min | `critical` |
| **Wolne odpowiedzi HTTP (p95 > 500 ms)** (`polls-high-latency-p95`) | `p95` czasu odpowiedzi HTTP > 0.5 s przez 2 min | `warning` |

Testowe wywołanie alertu: `docker compose -f monitoring/docker-compose.yaml stop web` (po > 2 min powiadomienie trafia do skrzynki Mailpit).

### Zrzuty ekranu

![Dashboard Polls w Grafanie](docs/screenshots/grafana-dashboard.png)

![Trace w Jaegerze z własnym spanem vote.save](docs/screenshots/jaeger-trace.png)

![Powiadomienie z alertu w Grafanie (Mailpit)](docs/screenshots/grafana-alert-notification.png)
