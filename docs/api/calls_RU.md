# Звонки и история

[English version](calls.md)

## История звонков

**Статус: Confirmed**

```http
GET https://dom.ufanet.ru/api/v1/skuds/call-history/?page=1&page_size=25
Authorization: JWT <UFANET_ACCESS_JWT>
```

Наблюдаемые поля звонка:

```json
{
  "uuid": "<CALL_UUID>",
  "called_at": "<OFFSET_AWARE_DATETIME>",
  "timezone": "<TIMEZONE_NAME>",
  "camera_number": "<CAMERA_NUMBER>",
  "address": "<ADDRESS>",
  "porch": "<PORCH>",
  "flat": "<FLAT>"
}
```

Это не полная схема — перечислены поля, которые реально использует интеграция.

## Медиа звонка

**Статус: Confirmed**

```http
POST https://dom.ufanet.ru/api/v1/cctv/history/
Authorization: JWT <UFANET_ACCESS_JWT>
Content-Type: application/json

{
  "uuid": "<CALL_UUID>"
}
```

Наблюдаемый ответ содержит URL с временными токенами для:

- `preview` MP4;
- архивного/media `url` MP4.

Эти URL содержат временные права доступа и не должны попадать в логи, диагностику,
Recorder-backed attributes или automation payload.

## Семантика времени

**Статус: Confirmed по реальным данным звонков**

`called_at` содержит timezone offset и задаёт авторитетный абсолютный момент звонка. Отдельное поле `timezone` может не совпадать с ожидаемой клиентом зоной/offset.

Правильная обработка:

1. распарсить `called_at` как aware datetime;
2. сохранить представленный абсолютный момент;
3. конвертировать его в нужную timezone для отображения;
4. не заменять timezone/offset без преобразования времени.

Простая подмена timezone у уже распарсенного datetime может сдвинуть событие на другой реальный момент.

## Идентификатор события

Интеграция использует `uuid` звонка для дедупликации. В имени автоматически сохранённого MP4 хранится только сокращённый SHA-256 reference, а не исходный UUID.

**Статус: поведение интеграции, не требование API.**

## Сценарии звонков в Android

В Android 4.4.0 обычный обработчик звонка запускает SIP-сессию по данным
входящего уведомления и ждёт входящий SIP-вызов.

В сценарии **добавления домофона по трубке** приложение инициирует отдельный
проверочный звонок на квартирную трубку. Оно проверяет доступность через
`POST /api/v4/registration_by_tube/check_ability/`, запрашивает звонок через
`POST /api/v4/registration_by_tube/registration_init/` и подтверждает код через
`POST /api/v4/registration_by_tube/registration_verify/`. Этот сценарий найден
в коде приложения и относится к подтверждению доступа по трубке.

## Представление в Home Assistant

Подтверждённая запись `call-history` является authoritative source для устойчивого
события Home Assistant даже в FCM-режиме. `reason=sip` используется как low-latency
сигнал на refresh, но push UUID не заменяет `call-history.uuid`.

Публичное `ufanet_intercom_call` и doorbell EventEntity намеренно не содержат
`preview_url`/`archive_url`. Через Home Assistant наружу передаются безопасные
metadata звонка и признаки `has_preview` / `has_archive`; токенизированные media URL
остаются runtime-данными.

В v0.33.0 событие публикуется по получении метаданных звонка. Доступность записи
и снимка обновляется у сенсора последнего звонка после отдельного запроса.
Для фильтрации события используйте `device_id` Home Assistant или `intercom_ref`,
если они есть в событии.

Текущая интеграция также использует то же подтверждённое событие в Companion
notification blueprint. Картинка берётся из приватной HA ImageEntity через
`/api/image_proxy/`, а action открытия двери вызывает выбранную Home Assistant
button entity, а не вставляет provider endpoint/credential в notification payload.

См. [../notifications_RU.md](../notifications_RU.md) для последовательности доставки,
Android live-validation, same-device safety model и задокументированного waiver для
недоступного отрицательного live-теста со вторым Ufanet device. У Android notification
block больше нет hard release gate; iOS action delivery не live-проверен.

## Общая лента звонков

Администратор может вызвать `ufanet_intercom.get_call_feed` или открыть **«Ещё» → «Звонки»**. Без `config_entry_id` лента объединяет подключённые аккаунты. Поле `limit` задаёт от 1 до 100 событий, по умолчанию 50. События упорядочены от новых к старым, время возвращается в UTC и отображается в часовом поясе Home Assistant.

По умолчанию сервис читает данные координатора. С `load_history: true` он запрашивает до четырёх страниц по 25 записей на аккаунт и сохраняет результат на 60 секунд. При частичном ответе `partial` принимает значение `true`. Поля события — непрозрачный `id`, `called_at` и отображаемое имя `intercom`. Для домофона без имени используется «Ufanet».
