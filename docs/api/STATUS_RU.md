# Матрица проверки API

[English version](STATUS.md)

Эта таблица — компактный индекс того, что проект действительно проверял. Все оговорки и детали находятся на соответствующих страницах документации.

Сервисы Home Assistant и результаты проверки платёжных ссылок и напоминаний описаны в документации аккаунта. [Счета и уведомления](account_RU.md)

| Раздел | Метод / endpoint | Статус | Примечание |
|---|---|---|---|
| Auth | `POST /api/v1/auth/auth_by_contract/` | **Confirmed** | Договор/пароль -> access + refresh JWT |
| Auth | `POST /api/v1/auth/refresh/` | **Confirmed** | Обновление токена |
| Auth | `POST cloud.ucams.ru/api/v0/auth/?ttl=20800` | **Confirmed** | JWT Ufanet -> токен UCAMS |
| Account | `GET /api/v0/contract/` | **Confirmed** | JWT Уфанет. Для раздела оплаты используются только `title` и `balance` каждого договора. |
| Account | `POST /api/company_service/provider` | **Confirmed** | Android 4.4.0 получает отсюда сведения о провайдере и `result.cams_server`. На проверенном аккаунте API указал `cloud.ucams.ru`. |
| Account | `GET /api/v0/object/` | **Confirmed** | Доступность подтверждена; схема ещё не описана |
| Уведомления | `GET /api/v1/notifications/?page=1` | **Confirmed** | JWT Уфанет. В журнале используются `title`, `body`, `created_at`; `next` указывает на наличие следующей страницы. |
| Счета | `GET smartmoney.ufanet.ru/api/v1/invoices/` | **Confirmed** | JWT Уфанет, ответ `count/next/previous/results`. Суммы проверенных счетов переданы строками, у всех проверенных записей статус `executed`. |
| Счета | `GET /api/v0/contract_info/get_all_contract/`, `GET /api/v0/camera_agent/customers/balance_detail/` | **Observed** | Android использует их для расширенной детализации. Проверенный аккаунт получил HTTP 403. Баланс договора доступен через `GET /api/v0/contract/`. |
| Счета | `POST my.ufanet.ru/api/v0/token/`, `GET /api/v0/service_management/get_balance_detail/` | **Experimental** | На проверенном аккаунте портал отклонил вход. Разбор истории проверен на тестовых данных. |
| Счета | `POST /api/v1/invoices/{id}/payment_url/` | **Observed** | Android запрашивает новую ссылку. Компонент открывает личный кабинет или поддерживаемую ссылку из уже полученного неоплаченного счёта. |
| FCM | `POST /api/v0/fcm/` | **Confirmed** | Тело регистрации из Android 4.0.14 успешно использовано headless Windows/Python client |
| FCM | Headless FIS/GCM/MCS receive | **Confirmed** | Без Android/Google Play Services получен реальный Ufanet push через `mtalk.google.com:5228` |
| FCM/Auth | `DELETE /api/v0/fcm/` | **Confirmed** | Controlled target исчез из inventory без вызова `logout_device`; уже выданный access JWT остался рабочим, а refresh JWT target стал возвращать HTTP 401. Независимая observer-авторизация сохранилась. После теста регистрация восстановлена свежим JWT login. |
| Device/Auth | `POST /api/v4/fcm_device/authorized_devices/` | **Confirmed** | Plain JWT controller без FCM-регистрации может читать endpoint. Live-строки содержат `device_id`, `title`, `last_update`, `is_call_access`, а также `os`/`os_display`; строки связаны с FCM/device registration state и не являются исчерпывающим независимым списком всех JWT. `devices_num_permission` наблюдается, но точная бизнес-семантика не подтверждена. |
| Device/Auth | `POST /api/v4/fcm_device/logout_device/` | **Confirmed** | Plain-JWT controller успешно отозвал другое тестовое устройство. Target исчез из inventory; уже выданный access JWT target остался рабочим, а refresh JWT target стал возвращать HTTP 401. Независимая observer-авторизация сохранилась. Targeted revoke из Home Assistant UI также live-проверен. |
| Push | `data.reason = "sip"` | **Confirmed** | Реальный payload содержит `username`, `password`, `server`, `skud_id`, `transport`, `contract`, `house_id`, `flat`, `time`, `uuid`; `from=<sender-id>`, priority `normal` |
| Push | `data.reason = "key_add"` | **Confirmed** | После регистрации реально незарегистрированного ключа через Home Assistant получены настоящие completion pushes. Проверенный success path соответствует `key_status == 0` и корректному `key_id`; отдельный 60-секундный timeout без ключа не дал дополнительного completion push. |
| Push | Уведомления камер `online` / `archive` | **Experimental** | Сопоставление камер покрыто тестами. Android Companion получил тестовые события Home Assistant и открыл LIVE и запись в архиве. Остаётся проверить доставку с реального FCM-события Уфанет. |
| SKUD | `GET /api/v0/skud/shared/` | **Confirmed** | Возвращает протестированный домофон |
| SKUD | `GET /api/v0/skud/` | **Observed** | На тестируемом аккаунте вернул `[]` |
| Возможности | `GET /api/v4/skud/features/` | **Confirmed** | Live-ответ содержал account feature `keys` |
| Возможности | `GET /api/v5/skud/features/` | **Confirmed** | Android 4.4.0 использует `data.features`. На проверенном общем аккаунте управление ключами не объявлено: `keys` отсутствует. |
| Домофоны | `POST /api/v0/intercoms/` | **Confirmed** | Фильтрованный запрос со страницей от `1` вернул `has_key_recording_support=true` |
| Ключи | `POST /api/v4/key/list/` | **Confirmed** | Live-проверены пустой и непустой ответы. Подтверждены поля элемента `id`, `external_id`, `name`, `create_date`, `devices`. Пустой и непустой inventory также проверены в HA. |
| Ключи | семантика выбранного ключа через `external_id` | **Confirmed** | Android использует `external_id` в `filters.key`; live-история проверенного физического ключа корректно обновляется. Прямое сравнение также подтвердило, что `external_id`/другие кандидатные server identifiers **не совпадают** с номером, нанесённым на этот ключ, поэтому публичное поле номера не выводится. |
| Ключи | `POST /api/v4/key/skud/<id>/auto_collect/enable/` | **Confirmed** | Home Assistant live-проверил реальное 60-секундное окно с незарегистрированным ключом: ключ был физически зарегистрирован, completion пришёл через `reason=key_add`. Один HTTP success по-прежнему не считается доказательством регистрации. |
| Ключи | `POST /api/v4/key/edit/` | **Confirmed** | Controlled live rename в Home Assistant реально изменил имя выбранного ключа. Inventory Ufanet обновляется с задержкой, поэтому runtime выполняет один write и ограниченные read-only refresh retries; автоматический post-write verification live-подтверждён, автоматического повторного write нет. |
| Ключи | `POST /api/v4/key/skud/<id>/delete/key/` | **Observed** | Android-клиент удаляет ключ телом `{key_id}`; destructive flow не реализован и не live-проверен. |
| Проходы | `POST /api/v4/key/skud/<id>/key/pass_history/` | **Confirmed** | Подтверждены пустой и непустой ответы. Live-поля записи: `key:str`, `key_name:str`, `time_passage:int`; пагинация начинается с `0`. |
| Проходы | `filters.key=<external_id>` | **Confirmed** | Privacy-safe live-probe и Home Assistant flow выбранного ключа вернули проходы реального зарегистрированного ключа; последующие обновления истории продолжили относиться к тому же физическому ключу. |
| Дверь | `GET /api/v0/skud/shared/<id>/open/?door=1` | **Confirmed** | Физическое действие; успешный `{"result":true}` |
| UCAMS | `POST /api/v0/cameras/this/` | **Confirmed** | Метаданные камеры/сервера/токенов; metadata capability `analytics` также live-подтверждена |
| UCAMS | `POST /api/v0/cameras/my/` | **Confirmed** | Пагинированный inventory камер аккаунта, включая домофонную и отдельные; production отбрасывает tokens/domains и публикует только opaque HA references |
| Аналитика | `analytics` в metadata камеры: `motion_alarm` | **Confirmed** | Проверенная live-камера объявляет аналитику движения; используется production v0.28.0 |
| Аналитика | `analytics` в metadata камеры: `perimeter_security` | **Observed** | Capability есть в Android-клиенте, но проверенный тариф её не объявляет; production runtime её не использует |
| Аналитика | `POST /api/v0/analytics/motion_alarm/report/` | **Confirmed** | HTTP 200; envelope `count/page/results`; поля события `id/date/length`; `date` авторитетен, `id` используется только как приватный opaque cursor |
| Аналитика | `POST /api/v0/analytics/archive_events/` | **Confirmed** | Read-only запрос на двух камерах. В проверенных окнах все строки: `type=motion_alarm`, итоговое число совпало со специализированным отчётом. |
| Аналитика | пагинация motion report | **Confirmed** | `page` содержит `current/next/previous/all/page_size`; сервер вернул page size 60 при меньшем `limit`. Request-поле пагинации пока не live-подтверждено, поэтому v0.28.0 разрешает неполный report только делением подтверждённого окна `start`/`end` и не продвигает cursor за неразрешённый промежуток |
| Live | `.../<camera>/index.m3u8?...` | **Confirmed** | HTTP 200 |
| Snapshot | `/api/v0/screenshots/<camera>.jpg?...` | **Confirmed** | Снимок работает |
| Архив | `recording_status.json?...request=ranges...` | **Confirmed** | Диапазоны `{from,duration}` |
| Архив | `archive-<start>-<duration>.m3u8` | **Confirmed** | HTTP 200 |
| Архив | `archive-<start>-<duration>.mp4` с `token_r` | **Not supported** | HTTP 403 в проверенной форме |
| Архив | Прямой MP4 с привязанным к интервалу `token_d` | **Confirmed** | На реальном HA домофон и отдельная камера приняли запросы на 20 секунд и отклонили выдачу токена на 19 секунд. Экспорт домофона на 60 секунд с началом вне границы минуты тоже сработал. |
| Звонки | `GET /api/v1/skuds/call-history/` | **Confirmed** | История с offset-aware `called_at` |
| Звонки | `POST /api/v1/cctv/history/` | **Confirmed** | URL preview/archive MP4 с токенами |
| Shared access | `GET /api/v4/token/shared/users/` | **Confirmed** | Пользователи с принятым доступом |
| Shared access | `POST /api/v4/token/shared/create_token/` | **Confirmed** | Создание invitation token |
| Shared access | `POST /api/v4/token/shared_device/` | **Confirmed** | Получатель принимает токен |
| Shared access | `POST /api/v4/token/delete/` | **Confirmed** | Отзыв принятого доступа |
| Временный гость | `GET /api/v1/skuds/skud_share_open/` | **Confirmed** | Список ссылок |
| Временный гость | `POST /api/v1/skuds/skud_share_open/` | **Confirmed** | `time` в минутах; проверено 3 часа |
| Временный гость | `DELETE /api/v1/skuds/skud_share_open/` | **Confirmed** | Отзыв проверен |

## Сверка реализованных функций с Android 4.4.0

Сравнили APK 4.0.14 и 4.4.0 (Android version code 429) по маршрутам и формированию запросов. Совпали авторизация договором и refresh, регистрация и отзыв FCM, список авторизованных устройств, список домофонов и открытие двери, история звонков и получение медиа, физические ключи и проходы, гостевые ссылки и общий доступ. В UCAMS сохранились HLS, JPEG, диапазоны архива и прямой MP4 с `token_d`. SmartMoney и журнал уведомлений используют прежние маршруты.

Android 4.4.0 заменил вызов `GET /api/v0/contract/` в своём профиле на `POST /api/company_service/provider`. Старый маршрут продолжает возвращать балансы в HA, а запрос детальных начислений Android на проверенном аккаунте вернул HTTP 403. В Android также появилась отдельная ветка биллинга Fnet.

Идентификаторы Firebase и ключ конфигурации совпали в обоих APK; причины `sip`, `key_add` и `invoice` сохранились. До исправления проверенный HA переходил на резервный опрос из-за ошибок `Incorrect padding` и `Invalid EC key` в `firebase-messaging` 0.4.5. После нормализации параметров `Crypto-Key` и `Encryption` приёмник восстановил соединение и обработал реальный push.

В live-аудите проверено чтение счетов, балансов, уведомлений, устройств, ключей и проходов, гостевых списков, HLS, JPEG и диапазонов архива. Отдельно проверен заголовок прямого MP4. История звонков вернула пустой список. Операции записи сопоставлены по коду Android.

## Правило обновления

При новом результате:

- обновляйте эту матрицу и подробную страницу одним commit;
- не ставьте **Confirmed** только на основании декомпилированного кода клиента;
- используйте **Experimental** для пользовательской интерпретации, которую намеренно выводим для проверки, но чья семантика ещё не доказана;
- статус **Not supported** относится только к точно проверенной форме запроса;
- не выводите непроверенные request-поля пагинации из одной только metadata ответа;
- для state-changing операций отдельно фиксируйте, был ли реально проверен побочный эффект, а не только HTTP-ответ;
- не публикуйте данные конкретного аккаунта, credentials, camera/event/key identifiers, точную историю событий или raw private responses.
