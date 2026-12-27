# Ufanet Intercom для Home Assistant

[English](README.md) | **Русский**

Пользовательская интеграция Home Assistant для домофонов Ufanet / «Умный дом», использующая облачные API официального мобильного приложения.

> Это независимая интеграция сообщества. Она не связана с Ufanet и не поддерживается компанией Ufanet.

## Возможности

- Настройка через интерфейс Home Assistant с использованием договора/логина Ufanet и пароля.
- Открытие двери через сущности Home Assistant `button`.
- LIVE-видео с камеры UCAMS и снимки.
- Обнаружение всех отдельных UCAMS-камер аккаунта как самостоятельных privacy-safe устройств Home Assistant.
- Просмотр видеоархива с диапазонами записи, масштабированием/перемещением таймлайна, метками звонков и read-only метками движения.
- История звонков, `ufanet_intercom_call`, нативные сущности **«Входящий звонок»** / **«Снимок последнего звонка»**, doorbell EventEntity и device trigger.
- Blueprint уведомлений Companion App: мгновенный текстовый push, приватное обновление картинкой Home Assistant, опциональная защищённая кнопка **«Открыть дверь»** и прямой переход **«Открыть камеру»**.
- Подключаемый шаблон уведомлений камер с переходом к прямому эфиру или записи события.
- Физические ключи для поддерживаемых домофонов: read-only счётчик/inventory, время последнего прохода, EventEntity/device trigger, validation-only **«Добавить физический ключ»**, privacy-safe сервисы списка/истории/переименования через opaque `key_ref` и вкладка **КЛЮЧИ** с историей выбранного ключа.
- Балансы, счета SmartMoney, ежедневные напоминания о неоплаченных счетах и журнал уведомлений Уфанет для администраторов.
- Read-only UCAMS `motion_alarm`: EventEntity **«Обнаружено движение»**, `ufanet_intercom_motion`, device trigger и метки на таймлайне архива.
- Выбор получения звонков: polling по умолчанию либо экспериментальный FCM с малой задержкой и резервным опросом.
- Privacy-safe управление авторизованными устройствами: канонический отзыв через `logout_device`, защита собственной регистрации Home Assistant и отдельный advanced FCM cleanup через opaque refs без raw provider IDs/tokens.
- Доступное только администраторам управление временными гостевыми ключами и принятым совместным доступом.
- Ручной экспорт архива в MP4 через `ffmpeg -c copy` в Home Assistant Media.
- Постоянная медиатека экспортов с ограничением срока хранения и общего объёма.
- Опциональное автоматическое сохранение MP4 вокруг новых звонков.
- Options Flow и диагностика Home Assistant с учётом конфиденциальности.
- Единая Lovelace-карточка: `custom:ufanet-intercom-card`.

## Релиз v0.33.0

В **v0.33.0** появились счета, журнал уведомлений Уфанет, переходы из уведомлений к камерам и опциональный прямой экспорт MP4. Перед обновлением проверьте фильтры событий и автоматизации массового отзыва устройств. [Список изменений](CHANGELOG.md#0330)

### Предыдущие проверки на реальных устройствах

В релизе **v0.32.0** появилась поддержка отдельных камер. Тогда на реальных устройствах проверили:

- Android actionable notifications на реальных звонках Ufanet;
- защищённое **«Открыть дверь»** с фактическим открытием настроенной двери и **«Открыть камеру»** для выбранной same-device камеры;
- timeout, post-open replacement и supersession вторым звонком без устаревших door actions;
- privacy-safe управление авторизованными устройствами и отдельно предупреждённый advanced FCM unregister, включая проверенное влияние на refresh-chain target;
- capability, непустой inventory, selected-key история и backend-verified rename физических ключей;
- end-to-end регистрация действительно нового физического ключа в реальном 60-секундном окне `auto_collect/enable`;
- настоящий headless-FCM `reason=key_add` с подтверждённым success rule (`key_status == 0` и parseable `key_id`) и последующим корректным inventory;
- отдельный 60-секундный no-key timeout без дополнительного `reason=key_add` completion push;
- повторные Lovelace reload/switch проверки без воспроизведения прежней **Configuration error**.

В опубликованном scope 0.32.0 не осталось hard functional blockers. iOS actionable-notification delivery не проверялся live и не заявляется Confirmed; удаление физического ключа намеренно не реализовано и остаётся вне scope; не наблюдавшиеся provider-specific enrollment error payloads не додумываются. Обезличенное подтверждение enrollment находится в `docs/api/key_enrollment_live_2026-09-09.md`; прежние pre-release audits сохранены как исторические snapshots в `docs/releases/`.

## Неофициальная документация API

В репозитории ведётся reverse-engineered документация интерфейсов Ufanet/UCAMS:

- [Документация API](docs/api/README_RU.md)
- [Матрица проверки API](docs/api/STATUS_RU.md)
- [Авторизация и управление устройствами](docs/api/auth_RU.md)
- [Физические ключи и журнал проходов](docs/api/keys_RU.md)
- [FCM / push-уведомления](docs/api/fcm_RU.md)
- [Безопасность](docs/api/security_RU.md)
- [Примеры curl](docs/api/examples/curl.md)
- [Read-only пример на Python](docs/api/examples/python.md)

Документация явно разделяет **Confirmed**, **Observed**, **Inferred**, **Experimental** и **Not supported**. State-changing поведение не переводится в Confirmed только по декомпилированному коду клиента или зелёному CI.

## Требования

- Home Assistant **2026.8.0 или новее**.
- Сетевой доступ к `dom.ufanet.ru`, `cloud.ucams.ru` и медиасерверам UCAMS, возвращаемым API.
- Для экспериментального FCM — исходящий HTTPS к endpoint Firebase/GCM registration endpoints и TLS к `mtalk.google.com:5228`.
- Для MP4-экспорта и JPEG последнего звонка — доступный `ffmpeg` в runtime Home Assistant.
- Учётная запись/договор Ufanet с уже имеющимся доступом к домофону в официальном приложении.

## Установка

### Через HACS (рекомендуется)

1. Откройте HACS, найдите **Ufanet Intercom** и скачайте интеграцию. Добавлять пользовательский репозиторий не нужно.
2. Перезапустите Home Assistant.
3. Откройте **Настройки → Устройства и службы → Добавить интеграцию**.
4. Выберите **Ufanet Intercom** и укажите тот же договор/логин и пароль, что используются в официальном приложении.

### Вручную

1. Скопируйте `custom_components/ufanet_intercom` в `config/custom_components/ufanet_intercom`.
2. Перезапустите Home Assistant.
3. Откройте **Настройки → Устройства и службы → Добавить интеграцию**.
4. Найдите **Ufanet Intercom** и укажите тот же договор/логин и пароль, что используются в официальном приложении.

## Lovelace-карточка

Для v0.33.0 добавьте основной ресурс как модуль JavaScript по этому URL.

```text
/ufanet_intercom/ufanet-archive-card.js?v=0.33.0
```

`?v=` должен совпадать с реально установленной версией интеграции/карточки.

Минимальная конфигурация:

```yaml
type: custom:ufanet-intercom-card
entity: camera.YOUR_UFANET_CAMERA
default_tab: live
```

Карточка содержит шесть вкладок:

- **LIVE** — видео, управление дверью, последний звонок и переход к записи звонка.
- **АРХИВ** — таймлайн, метки звонков/движения, экспорт MP4 и медиатека экспортов.
- **ГОСТИ** — приглашения, принятый shared access, временные ключи и отзыв.
- **УСТРОЙСТВА** — provider authorized-device inventory, защита собственной HA registration, canonical targeted/bulk отзыв через `logout_device`, а также отдельный сворачиваемый advanced FCM-раздел для прямого `DELETE /api/v0/fcm/` с предупреждением об invalidation refresh authorization.
- **КЛЮЧИ** — свежий inventory, история выбранного ключа, запуск 60-секундной регистрации и переименование через opaque `key_ref`; provider identifiers и предполагаемый физический номер не выводятся, удаление ключей отсутствует.
- **ДИАГНОСТИКА** — token-free runtime health, polling, FCM authorization, UCAMS/archive и autosave.

Вкладка **КЛЮЧИ** и логика управления устройствами реализованы packaged frontend extensions. Интеграция сама регистрирует/загружает их; extensions ждут `custom:ufanet-intercom-card`, поэтому отдельно добавлять их в Lovelace Resources не требуется. Основной ресурс карточки остаётся настроен как раньше.

### Отдельные UCAMS-камеры (с v0.32.0)

Если в аккаунте есть UCAMS-камеры, не привязанные к домофону, интеграция создаёт для них отдельные устройства Home Assistant. Та же конфигурация `custom:ufanet-intercom-card` может указывать на live-сущность отдельной камеры. В таком режиме карточка оставляет только **LIVE** и **АРХИВ** и скрывает управление дверью, звонки, гостей, авторизованные устройства, физические ключи и диагностику домофона.

Для отдельной камеры поддерживаются live HLS, JPEG-снимки, позиция и навигация по архиву, события/метки движения, ручной MP4-экспорт и медиатека экспортов. Home Assistant получает только стабильную opaque-ссылку камеры; provider camera number, media tokens, server domains и raw analytics остаются внутри интеграции.

Реализация PR #17 live-проверена 15 сентября 2026 года: обнаружение без дубля домофонной камеры, live-видео, снимки, переходы и управление архивом, motion/timeline, MP4 export/library, обновления Lovelace и сохранение состояния после полного рестарта Home Assistant прошли без замечаний. Это подтверждение относится к протестированному аккаунту; реализация опубликована в v0.32.0.

## Настройки

Откройте **Настройки → Устройства и службы → Ufanet Intercom → Настроить**.

Основные параметры: режим получения звонков, polling interval, сколько секунд брать до звонка, длительность/шаг архива, ограничения хранения MP4 и автоматическое сохранение видео звонков. YAML конкретной карточки остаётся локальным override там, где это поддерживается.

### Режимы получения звонков

- **`polling` (по умолчанию)** читает `call-history` с выбранным интервалом и не требует дополнительной настройки.
- **`fcm` (экспериментально)** использует локальный headless FCM receiver как low-latency сигнал. `call-history` остаётся authoritative. До подтверждения MCS работает обычный polling; при исправном FCM сохраняется контрольный опрос раз в 300 секунд, а при разрыве нормальный polling восстанавливается автоматически.

FCM watchdog отличает запуск задачи от установленного транспорта, позволяет библиотеке обрабатывать короткие reconnect и пересоздаёт окончательно остановленный/зависший listener с backoff. Repairs покрывает длительный сбой listener, восстановление повреждённого private state и отложенную очистку регистрации без публикации credentials/push payload.

FCM-значения не распространяются в репозитории. Продвинутый пользователь извлекает их локально из своей декомпилированной копии официального Android-приложения:

```bash
python tools/research/fcm_probe_py/extract_firebase_config.py /путь/к/decompiled-app -o firebase_config.json
```

Скопируйте результат в `/config/ufanet_intercom/firebase_config.json`, выберите `fcm` и оставьте относительный путь `ufanet_intercom/firebase_config.json`. Интеграция читает JSON, но не копирует Firebase values в ConfigEntry/diagnostics. Подробности: [FCM API](docs/api/fcm_RU.md).

## Автоматизации звонка и Companion notifications

Для каждого домофона с историей звонков создаётся бинарный сенсор **«Входящий звонок»** и соответствующий device trigger. Нативный doorbell EventEntity представляет тот же подтверждённый звонок стандартным типом `ring` Home Assistant.

Сущность **«Снимок последнего звонка»** приватно загружает tokenized provider preview, извлекает JPEG через локальный `ffmpeg` с анонимным перематываемым источником и хранит только JPEG. `preview_url`/`archive_url` не публикуются в entity state или `ufanet_intercom_call`.

Рекомендуемый blueprint: [`incoming_call_notification.yaml`](blueprints/automation/ufanet_intercom/incoming_call_notification.yaml). Выберите домофон, Companion device, соответствующие **«Последний вызов»** / **«Снимок последнего звонка»**, matching live `camera.*`, точную кнопку **«Открыть дверь»** того же HA device и при необходимости image delay/action timeout/fallback URI/notification channel.

Blueprint отправляет текст немедленно, затем при готовности JPEG заменяет то же stable-tag уведомление картинкой через `/api/image_proxy/`. В реальном звонке **«Открыть дверь»** работает только в пределах timeout и только для button того же Home Assistant device. Принадлежность проверяется повторно непосредственно перед `button.press`. **Ручной запуск blueprint физическую кнопку открытия не показывает.**

**«Открыть камеру»** открывает More Info выбранной live-камеры через `more-info-entity-id`; при отсутствии/несовпадении selection используется fallback URI панели. Одно Ufanet device может содержать live и archive camera, поэтому live entity нужно выбирать явно.

Android live-проверен по полному текущему release-validation action lifecycle, включая замену pending action вторым звонком и post-open replacement. Единственный не выполненный notification case — отрицательный тест, требующий второго Ufanet device; этот live-тест явно waived после задокументированного targeted security review без отмены same-device/cross-device runtime guards. Payload соответствует общей action-схеме Android/iOS Companion, но iOS action delivery на реальном устройстве пока не проверялся и не объявляется live-confirmed. Подробности: [docs/notifications_RU.md](docs/notifications_RU.md).

## Уведомления с переходом к камере

Шаблон [Ufanet camera notification](blueprints/automation/ufanet_intercom/camera_notification.yaml) отправляет уведомление Companion App при событии камеры Уфанет. Выберите камеру или домофон, телефон и путь к панели, на которой есть карточка этого устройства. Для получения событий включите режим FCM интеграции.

Нажатие на уведомление `online` открывает LIVE. Уведомление `archive` открывает запись перед временем события в пределах того же непрерывного участка. Если запись уже недоступна, карточка сообщит об этом.

Шаблон экспериментальный. Переходы по ссылкам проверены на работающей панели Home Assistant. Доставка уведомления на телефон целиком ещё требует проверки.

## Физические ключи и проходы

Для каждого домофона с `has_key_recording_support` создаются:

- **«Физические ключи»** — числовое количество и read-only `keys` только с `name` и UTC `created_at`;
- **«Последний проход по ключу»** — timestamp последнего прохода;
- EventEntity **«Проход по физическому ключу»** и соответствующий device trigger.

Отдельный coordinator опрашивает API раз в 60 секунд. Capability, inventory и passage-history health отслеживаются отдельно: временная ошибка истории больше не переводит реально поддерживаемый домофон в `unsupported`. Первый успешный poll истории устанавливает baseline и не воспроизводит старые проходы; private cursor защищает от дублей после reload. Публичный passage event содержит только `key_name` и `occurred_at`; private provider identifiers и полная история не публикуются.

Read-only key/history flow live-подтверждён на непустом аккаунте:

- `/api/v4/key/list/` вернул реальный ключ с `id`, `external_id`, `name`, `create_date`, `devices`;
- `/api/v4/key/skud/<id>/key/pass_history/` вернул реальные проходы;
- live поле `key` в passage item приходит как numeric JSON string;
- Android-compatible фильтрация выбранного ключа использует `filters.key=<external_id>`;
- выбор ключа в Lovelace загрузил его passage times в нижней части вкладки;
- физический номер на этом ключе не совпал с кандидатами-идентификаторами сервера, но `external_id` продолжил выбирать правильную обновляющуюся историю.

Для управления `ufanet_intercom.list_physical_keys` возвращает только opaque `key_ref`, `name` и `created_at`. И provider `id`, и `external_id` остаются внутренними. Поле физического номера не публикуется, поскольку live-тест опроверг эту интерпретацию.

Интеграция предоставляет **«Добавить физический ключ»** (`mdi:key-plus`) только для поддерживаемых домофонов. Кнопка повторяет Android-observed 60-секундный `auto_collect/enable` flow. Успешный HTTP означает только включение enrollment mode; новый ключ нужно физически приложить к считывателю в течение 60 секунд. End-to-end live-тест подтвердил успешную регистрацию действительно нового ключа через этот flow.

FCM listener распознаёт `reason=key_add`, немедленно обновляет key inventory и отправляет account-level privacy-minimized событие `ufanet_intercom_key_enrollment`. Проверенный success path имеет статус **Confirmed** после реальной регистрации нового ключа и headless-FCM completion. Private provider identifiers, raw message text и push payload не публикуются; не наблюдавшиеся provider-specific error payloads не додумываются.

`ufanet_intercom.rename_physical_key` принимает только `key_ref` и новое имя. Перед изменением перечитывается свежий inventory, ref разрешается только внутри выбранного домофона, а provider edit request отправляется один раз. Controlled live-тест подтвердил, что `/api/v4/key/edit/` действительно меняет имя выбранного ключа. Так как inventory Ufanet eventual-consistent, сервис выполняет ограниченные read-only refresh retries и возвращает success только после наблюдения нового имени; этот automatic verification path также live-проверен. State-changing POST автоматически не повторяется.

Вкладка **КЛЮЧИ** использует эти response-services. Нажмите **«Все проходы»** для общего журнала или выберите ключ для его истории. Журнал использует имена ключей, уже привязанных к этому домофону. **«Добавить ключ»** вызывает кнопку регистрации этого же устройства и показывает 60-секундный отсчёт. Переименование требует явного подтверждения и считает успехом только `verified: true`. Подробности в [документации ключей](docs/api/keys_RU.md).

Администратор может переименовать привязанный ключ и у домофона, для которого Уфанет не заявляет поддержку записи проходов.

## Аналитика движения

Для камер с live-confirmed capability `motion_alarm` интеграция создаёт EventEntity **«Обнаружено движение»** / device trigger и privacy-minimized `ufanet_intercom_motion`. Архивный таймлайн может показывать read-only timestamps движения. Provider camera/cursor IDs, screenshots, recognition data и raw history не публикуются. Подробности: [docs/api/analytics_RU.md](docs/api/analytics_RU.md).

## Автоматическое сохранение звонков и локальная медиатека

Автосохранение по умолчанию отключено. После включения звонок экспортируется асинхронно, когда нужный post-call интервал появился в UCAMS archive. Raw call UUID хешируется перед использованием для локальной дедупликации имени файла.

Ручные и автоматические MP4 сохраняются в Home Assistant Media `ufanet_intercom/`. Вкладка **АРХИВ** показывает ролики выбранной камеры, позволяет открыть/скачать/удалить их и применяет настроенные ограничения срока/объёма.

В настройках интеграции можно экспериментально включить скачивание MP4 напрямую из UCAMS для клипов длиной от 20 секунд после обрезки по границе записи. Более короткие клипы и случаи отказа сервера используют стандартный экспорт через HLS и FFmpeg. Оба варианта сохраняют файлы в одну медиатеку с одинаковыми правилами хранения. [Подробности экспорта](docs/api/archive_RU.md#прямой-mp4-с-token_d).

## Счета и оплата

В карточке домофона откройте **«Счета»**. Она использует учётную запись выбранного устройства. Для отдельной карточки добавьте **Ufanet bills and payments** на панель или укажите её тип в YAML:

```yaml
type: custom:ufanet-billing-card
```

Нажмите **«Загрузить»**, чтобы увидеть баланс договоров и список счетов SmartMoney с суммами, датами и статусами. Для отдельной карточки при нескольких подключениях Уфанет укажите `config_entry_id` нужной записи интеграции Home Assistant.

Фоновая проверка запрашивает счета при первом запуске и затем раз в 24 часа. При неоплаченном счёте Home Assistant показывает одно уведомление для аккаунта. После того как проверка подтвердит оплату всех счетов, уведомление исчезнет. Перезапуск сохраняет расписание проверки.

Данные доступны администраторам Home Assistant. Для оплаты можно открыть личный кабинет Уфанет. Если в неоплаченном счёте уже есть поддерживаемая платёжная ссылка, карточка также предложит открыть форму Т-Банка. Реквизиты и подтверждение платежа остаются на платёжном сайте. [Способы оплаты Уфанет](https://help.ufanet.ru/balance/pay2)

## Уведомления Уфанет

Откройте **«Уведомления»** в карточке домофона и нажмите **«Загрузить»**. Журнал показывает заголовок, текст и дату сообщений Уфанет для выбранного аккаунта. Данные доступны администраторам Home Assistant.

Для отдельной карточки на панели используйте `type: custom:ufanet-notifications-card`. При нескольких подключениях укажите `config_entry_id` нужной записи Уфанет.

## Безопасность

- JWT Ufanet/UCAMS и Firebase/FCM credentials намеренно не выводятся в diagnostics.
- Гостевые ссылки являются временными capabilities доступа.
- Открытие двери — реальное физическое действие; карточка/notification требуют явного действия пользователя, а notification добавляет same-device guards.
- Запуск physical-key enrollment изменяет состояние контроля доступа и не должен использоваться как health check или автоматическое действие.
- Provider identifiers физических ключей, включая `external_id`, остаются private runtime data и не попадают в public service responses, sensor attributes, events или diagnostics.
- Публичное управление физическими ключами использует intercom-scoped opaque `key_ref`; rename перечитывает inventory до изменения, отправляет один provider write и подтверждает результат ограниченными read-only refresh retries.
- Tokenized call-media URL остаются внутренними runtime-данными; image entity хранит только созданный JPEG.
- Управление авторизованными устройствами использует `authorization_ref`, advanced FCM cleanup — `fcm_ref`; raw provider device IDs/tokens не выводятся. Оба live-проверенных destructive flow инвалидируют refresh authorization target, хотя уже выданный access JWT может временно работать.
- Motion provider cursor хранится только в private storage и наружу выводятся лишь нормализованные timestamps.

Подробности: [docs/api/security_RU.md](docs/api/security_RU.md).

## Диагностика проблем

Перед issue о packaging/frontend запустите:

```bash
python scripts/release_check.py
```

В Home Assistant используйте вкладку **ДИАГНОСТИКА** или **Скачать диагностику** на странице интеграции/устройства.

Если `ffmpeg` недоступен или извлечение JPEG последнего звонка несколько раз завершается ошибкой, Home Assistant создаёт Repairs warning. Звонки, архив и управление дверью продолжают работать; после успешного JPEG warning закрывается.

## Разработка и проверка релиза

`python scripts/release_check.py --strict-hacs` вместе с GitHub CI проверяет packaging, Python/JSON/JavaScript, ссылки методов/сервисов карточки, HACS/Hassfest и согласованность release versions.

**Green CI не заменяет обязательный физический/live test.** Перед tag/release нужно закрыть `REQUIRED VALIDATION BEFORE ANY RELEASE` в активном PR, обновить evidence labels/docs/CHANGELOG и только затем одним release-prep изменением поднять все версии/cache-bust URL на точном release candidate. См. [PUBLISHING.md](PUBLISHING.md).

## Лицензия

Проект распространяется по [MIT License](LICENSE).

Copyright © 2026 [alphazulu](https://github.com/alphazulu).

Разрешены коммерческое использование, изменение, распространение, сублицензирование и включение в проприетарные продукты. В копиях или существенных частях ПО должны сохраняться copyright notice и текст разрешения MIT License.

## Репозиторий

https://github.com/alphazulu/ufanet-intercom-home-assistant

### Общая лента звонков домофонов

Добавьте одну карточку Lovelace для звонков всех подключённых учётных записей Уфанет и доступных домофонов, от новых к старым:

```yaml
type: custom:ufanet-call-feed-card
limit: 50
```

Карточка входит в существующий ресурс карточки архива. Необязательный `config_entry_id` ограничивает ленту одной учётной записью; без него показываются все. Лента использует уже имеющуюся историю координатора и события входящих вызовов. Кнопка **Загрузить историю** явно запрашивает до четырёх страниц (25 записей) на учётную запись; кэш действует 60 секунд. Дополнительного периодического опроса нет. Время показывается в часовом поясе Home Assistant. Сервис `ufanet_intercom.get_call_feed` и карточка доступны только администраторам, не возвращают медиа-ссылки, номера квартир или идентификаторы камер провайдера и не управляют дверями. Лента ограничена 100 уникальными вызовами и сохраняет доступные данные при частичном сбое.
