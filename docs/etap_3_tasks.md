# Lista tasków — Etap 3 (OpenTelemetry, metryki, trace'y i monitoring)

Na podstawie `docs/etap_3.md` oraz aktualnego stanu repozytorium.

---

## 1. Przygotowanie zależności i smoke test monitoringu
- [x] Dodać pakiety OpenTelemetry do `requirements.txt` (oraz zsynchronizować `requirements.in`):
  - `opentelemetry-sdk`
  - `opentelemetry-exporter-otlp`
  - `opentelemetry-instrumentation-django`
  - `opentelemetry-instrumentation-psycopg`
  - `opentelemetry-instrumentation-logging`
- [x] Utworzyć `monitoring/.env` na bazie `monitoring/.env.example` i ustawić `GRAFANA_ADMIN_PASSWORD` (`.env` jest już w `.gitignore`).
- [x] Uruchomić stos monitoringu w `monitoring/` (`docker compose up -d`).
- [x] Wykonać smoke test przed modyfikacją kodu aplikacji:
  - `docker compose --profile smoke run --rm telemetrygen-traces`
  - `docker compose --profile smoke run --rm telemetrygen-metrics`
- [x] Sprawdzić w Grafanie (`http://localhost:3000`), że dashboard **Dashboards → Polls → Smoke test (telemetrygen)** pokazuje metrykę `gen` i trace'y serwisu `smoke-test`.

## 2. Moduł telemetrii w aplikacji i konfiguracja Gunicorna
- [x] Utworzyć `mysite/telemetry.py` z funkcją `init_telemetry()`, która:
  - tworzy `Resource` z `service.name` (np. z `OTEL_SERVICE_NAME`, domyślnie `polls`) i `service.version`,
  - konfiguruje `TracerProvider` z eksporterem OTLP (endpoint z `OTEL_EXPORTER_OTLP_ENDPOINT`),
  - konfiguruje `MeterProvider` z `PeriodicExportingMetricReader` i eksporterem OTLP,
  - włącza automatyczną instrumentację: `DjangoInstrumentor`, `PsycopgInstrumentor`, `LoggingInstrumentor`.
- [x] Utworzyć `gunicorn.conf.py` z:
  - ustawieniami `bind` (z uwzględnieniem `PORT`), `workers` (z uwzględnieniem `GUNICORN_WORKERS`), `accesslog = "-"`, `errorlog = "-"`,
  - hookiem `post_fork(server, worker)` wywołującym `init_telemetry()` w każdym workerze.
- [x] Zaktualizować `CMD` w `Dockerfile`, aby uruchamiał Gunicorna z plikiem konfiguracyjnym: `gunicorn -c gunicorn.conf.py mysite.wsgi:application`.

## 3. Podłączenie aplikacji do stosu monitoringu
- [x] Podłączyć aplikację do OpenTelemetry Collectora (przez `docker-compose.yml` / `monitoring/docker-compose.yaml` w sieci `monitoring`, albo z klastra K8s na `<IP hosta>:4317`).
- [x] Ustawić w środowisku aplikacji wymagane zmienne:
  - `OTEL_SERVICE_NAME=polls`
  - `OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4317` (w Dockerze) lub `http://<IP_hosta>:4317` (z K8s)
  - `OTEL_SEMCONV_STABILITY_OPT_IN=http`
- [x] Zbudować i uruchomić aplikację, a następnie zweryfikować w Jaegerze (`http://localhost:16686`), że pojawiają się automatyczne trace'y requestów HTTP wraz z zapytaniami SQL.

## 4. Własne metryki i własny span
- [x] Zdefiniować **co najmniej 3 własne metryki** z **co najmniej 2 różnych typów** (Counter / Histogram / ObservableGauge), każda z uzupełnionym `description` i `unit`, np.:
  - `polls.votes` (`Counter`, unit `{vote}`, atrybut `question_id`) — w `polls/views.py` (`vote`) po `save()`,
  - `polls.vote.errors` (`Counter`, unit `{error}`) — w `polls/views.py` (`vote`) w gałęzi `except`,
  - `polls.vote.duration` (`Histogram`, unit `s`) — czas obsługi głosu w `polls/views.py` (`vote`),
  - `polls.questions` (`ObservableGauge`, unit `{question}`) — callback z `Question.objects.count()`.
- [x] Dodać **co najmniej jeden własny span** w `polls/views.py` (np. `vote.save` wokół zapisu głosu z atrybutem `poll.question_id`).
- [x] Zweryfikować w Jaegerze, że własny span pojawia się zagnieżdżony pod spanem HTTP.

## 5. Logi skorelowane z trace'ami
- [x] Zaktualizować `LOGGING` w `mysite/settings.py`, aby logi trafiały na `stdout` i zawierały `trace_id` (wstrzykiwany przez `LoggingInstrumentor`, np. `%(otelTraceID)s`).
- [x] Dodać logowanie w widoku `vote` w `polls/views.py`:
  - `INFO` przy poprawnie oddanym głosie,
  - `WARNING` przy błędzie (brak wybranej odpowiedzi).
- [x] Zweryfikować korelację: odczytać `trace_id` z logów (`docker logs` / `kubectl logs`) i odnaleźć ten konkretny trace w Jaegerze.

## 6. Rozszerzenie konfiguracji OpenTelemetry Collectora
- [x] W `monitoring/otel-collector/config.yaml`:
  - dodać procesor `memory_limiter`,
  - umieścić `memory_limiter` jako **pierwszy** procesor w pipeline'ach `traces` i `metrics` (przed `batch`),
  - przełączyć eksporter `debug` na `verbosity: detailed`.
- [x] Wysłać request do aplikacji i sprawdzić w logach Collectora (`docker compose logs -f otel-collector`), że widać własny span oraz własne metryki.

## 7. Dashboard i eksploracja w Grafanie
- [x] Zbudować własny dashboard dla aplikacji Polls z panelami:
  1. liczba requestów na sekundę (RPS),
  2. odsetek błędów (odpowiedzi `5xx`),
  3. czas odpowiedzi `p95` (`histogram_quantile`),
  4. własne metryki (np. głosy w czasie, błędy głosowania, liczba pytań).
- [x] Wyeksportować dashboard (**Share → Export → Save to file**) i zapisać go jako nowy plik `*.json` w `monitoring/grafana/`.
- [x] Zrestartować kontener Grafany i potwierdzić, że dashboard ładuje się automatycznie z provisioningu.
- [x] W Grafanie w **Explore → Jaeger** obejrzeć trace wybranego requestu.

## 8. Skrypt generujący ruch i test end-to-end
- [x] Napisać prosty skrypt generujący ruch (np. `curl` w pętli), który:
  - otwiera listę pytań,
  - oddaje poprawny głos,
  - głosuje bez wyboru odpowiedzi,
  - wchodzi na nieistniejący URL (404).
- [x] Uruchomić skrypt i potwierdzić, że dane pojawiają się w Prometheusie (`http://localhost:9090`), Grafanie i Jaegerze.

## 9. Alerty w Grafanie *(opcjonalne / bonus)*
- [x] Skonfigurować w Grafana Alerting **co najmniej 2 alerty**, np.:
  - brak danych z aplikacji przez > 2 min,
  - odsetek odpowiedzi `5xx` > 5% przez 5 min,
  - *(opcjonalnie)* wolne odpowiedzi: `p95` > 500 ms.
- [x] Skonfigurować kanał powiadomień (np. e-mail / webhook — **nie commitować sekretnego URL-a webhooka do repo**).
- [x] Wywołać alert testowo (np. zatrzymać aplikację) i zrobić zrzut ekranu powiadomienia.

## 10. Dokumentacja i checklist oddania
- [x] Dodać sekcję **„Monitoring”** w `README.md` zawierającą:
  - instrukcję uruchomienia,
  - listę własnych metryk (nazwa, typ, co mierzy i po co),
  - zrzuty ekranu: dashboard pod ruchem, trace w Jaegerze z własnym spanem oraz (jeśli zrobione) powiadomienie z alertu.
- [x] Końcowa weryfikacja wymaganych artefaktów w repozytorium:
  - [x] Kod: `mysite/telemetry.py`, własne metryki i span w `polls/views.py`, `gunicorn.conf.py`, zmiany w `mysite/settings.py`, `requirements.txt`, `Dockerfile`.
  - [x] Katalog `monitoring/`: rozszerzony `otel-collector/config.yaml`, podłączona aplikacja, wyeksportowany dashboard `monitoring/grafana/*.json`.
  - [x] Skrypt generujący ruch.
  - [x] Sekcja **„Monitoring”** w `README.md`.
  - [x] Brak sekretów (`.env`, webhooki) w git.
