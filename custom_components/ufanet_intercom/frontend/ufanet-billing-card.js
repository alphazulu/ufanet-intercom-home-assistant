(() => {
  const billingTag = "ufanet-billing-card";
  const notificationsTag = "ufanet-notifications-card";
  const detailsTag = "ufanet-contract-details-card";
  const historyTag = "ufanet-billing-history-card";
  if (customElements.get(billingTag) && customElements.get(notificationsTag) && customElements.get(detailsTag) && customElements.get(historyTag)) return;

  const labels = {
    ru: {
      title: "Счета и оплата Уфанет",
      load: "Загрузить",
      refresh: "Обновить",
      loading: "Загрузка…",
      admin: "Доступно администраторам Home Assistant.",
      error: "Не удалось получить счета. Проверьте конфигурацию карточки.",
      balances: "Баланс договоров",
      noContracts: "Уфанет не вернул договоры.",
      contractsUnavailable: "Данные о договорах недоступны.",
      invoices: "Счета",
      lastCheck: "Проверено автоматически",
      noCheck: "Автопроверка ещё не выполнена",
      noInvoices: "На этой странице счетов нет.",
      invoicesUnavailable: "Данные о счетах недоступны.",
      invoice: "Счёт",
      in_progress: "Ожидает оплаты",
      executed: "Оплачен",
      failed: "Оплата не прошла",
      unknown: "Статус неизвестен",
      unavailable: "Недоступно",
      created: "Выставлен",
      paid: "Оплачен",
      blocked: "Дата блокировки",
      previous: "Назад",
      next: "Далее",
      page: "Страница",
      portal: "Оплата в личном кабинете",
      checkout: "Открыть оплату счёта",
      journal: "Уведомления Уфанет",
      noNotifications: "На этой странице уведомлений нет.",
      notificationError: "Не удалось загрузить уведомления.",
    },
    en: {
      title: "Ufanet bills and payments",
      load: "Load",
      refresh: "Refresh",
      loading: "Loading…",
      admin: "Available to Home Assistant administrators.",
      error: "Could not load billing. Check the card configuration.",
      balances: "Contract balances",
      noContracts: "Ufanet returned no contracts.",
      contractsUnavailable: "Contract information is unavailable.",
      invoices: "Invoices",
      lastCheck: "Last automatic check",
      noCheck: "Automatic check pending",
      noInvoices: "There are no invoices on this page.",
      invoicesUnavailable: "Invoices are unavailable.",
      invoice: "Invoice",
      in_progress: "Awaiting payment",
      executed: "Paid",
      failed: "Payment failed",
      unknown: "Unknown status",
      unavailable: "Unavailable",
      created: "Issued",
      paid: "Paid",
      blocked: "Block date",
      previous: "Previous",
      next: "Next",
      page: "Page",
      portal: "Pay in the Ufanet account",
      checkout: "Open invoice checkout",
      journal: "Ufanet notifications",
      noNotifications: "There are no notifications on this page.",
      notificationError: "Could not load notifications.",
    },
  };

  const styles = `
    ha-card { overflow: hidden; }
    ha-card.embedded { background: transparent; border: 0; box-shadow: none; }
    main { padding: 18px; display: grid; gap: 16px; }
    header, nav, .row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 14px; }
    header h2, .row > :first-child { flex: 1 1 145px; }
    h2, h3, p { margin: 0; }
    h2 { font-size: 1.15rem; }
    h3 { font-size: 0.95rem; margin-bottom: 6px; }
    ul { list-style: none; padding: 0; margin: 0; }
    li { padding: 8px 0; border-top: 1px solid var(--divider-color); overflow-wrap: anywhere; }
    small, p { color: var(--secondary-text-color); }
    small { display: block; margin-top: 3px; }
    .notification-body { margin-top: 5px; white-space: pre-wrap; }
    strong { font-variant-numeric: tabular-nums; white-space: nowrap; }
    .payment-attention { border-left: 3px solid var(--warning-color, #e4a11b); padding-left: 10px; }
    button, a { color: var(--primary-color); }
    button { font: inherit; background: transparent; padding: 6px 10px;
      border: 1px solid var(--divider-color); border-radius: 6px; cursor: pointer; }
    button:disabled { opacity: 0.55; cursor: default; }
  `;

  function element(parent, tagName, text) {
    const node = document.createElement(tagName);
    if (text !== undefined) node.textContent = text;
    parent.append(node);
    return node;
  }

  function button(parent, label, action, disabled = false) {
    const node = element(parent, "button", label);
    node.type = "button";
    node.disabled = disabled;
    node.addEventListener("click", action);
  }

  function paymentLink(parent, href, label) {
    const node = element(parent, "a", label);
    node.href = href;
    node.target = "_blank";
    node.rel = "noopener noreferrer";
  }

  class UfanetAccountCard extends HTMLElement {
    constructor() {
      super();
      this.attachShadow({ mode: "open" });
      element(this.shadowRoot, "style", styles);
      this._card = element(this.shadowRoot, "ha-card");
      this._request = 0;
    }

    setConfig(config) {
      this._config = config;
      this._card.classList.toggle("embedded", config.embedded === true);
      this._reset();
      this._render();
    }

    set hass(hass) {
      const previous = this._hass;
      this._hass = hass;
      const userChanged = previous?.user?.id !== hass.user?.id ||
        previous?.user?.is_admin !== hass.user?.is_admin || previous?.connection !== hass.connection;
      if (userChanged) this._reset();
      if (userChanged || previous?.language !== hass.language) this._render();
    }

    connectedCallback() {
      this._render();
    }

    disconnectedCallback() {
      this._reset();
      this._card.replaceChildren();
    }

    getCardSize() {
      return this._data ? 5 : 2;
    }

    _reset() {
      this._request += 1;
      this._data = null;
      this._busy = false;
      this._error = false;
    }

    async _load(page, force = false) {
      if (this._busy || !this._hass?.user?.is_admin) return;
      const request = ++this._request;
      this._busy = true;
      this._error = false;
      this._render();
      try {
        const serviceData = { page };
        if (force && this.localName !== notificationsTag) serviceData.force = true;
        if (this._config.config_entry_id) {
          serviceData.config_entry_id = this._config.config_entry_id;
        }
        if (this._config.device_id) {
          serviceData.device_id = this._config.device_id;
        }
        const result = await this._hass.callWS({
          type: "call_service",
          domain: "ufanet_intercom",
          service: this.localName === notificationsTag ? "get_notifications" : "get_billing",
          service_data: serviceData,
          return_response: true,
        });
        if (request === this._request) this._data = result.response;
      } catch {
        if (request === this._request) this._error = true;
      } finally {
        if (request === this._request) {
          this._busy = false;
          this._render();
        }
      }
    }

    _render() {
      if (!this.isConnected || !this._config || !this._hass) return;
      this._card.replaceChildren();
      const language = this._hass.language?.split("-")[0] === "ru" ? "ru" : "en";
      const text = labels[language];
      const journal = this.localName === notificationsTag;
      const main = element(this._card, "main");
      const header = element(main, "header");
      element(header, "h2", this._config.title || (journal ? text.journal : text.title));
      if (!this._hass.user?.is_admin) {
        element(main, "p", text.admin);
        return;
      }
      button(header, this._data ? text.refresh : text.load,
        () => this._load(this._data?.page ?? 1, Boolean(this._data)), this._busy);
      if (this._busy || this._error) {
        const error = journal ? text.notificationError : text.error;
        element(main, "p", this._busy ? text.loading : error)
          .setAttribute("role", "status");
      }
      const data = this._data;
      if (!data) return;
      const group = journal
        ? this._renderNotifications(main, data, text, language)
        : this._renderBilling(main, data, text, language);
      if (data.page > 1 || data.has_more) {
        const nav = element(group, "nav");
        nav.setAttribute("aria-label", journal ? text.journal : text.invoices);
        button(nav, text.previous, () => this._load(data.page - 1), this._busy || data.page === 1);
        element(nav, "span", `${text.page} ${data.page}`);
        button(nav, text.next, () => this._load(data.page + 1), this._busy || !data.has_more);
      }
    }

    _renderNotifications(main, data, text, language) {
      const section = element(main, "section");
      if (!data.notifications?.length) {
        element(section, "p", text.noNotifications);
        return section;
      }
      const list = element(section, "ul");
      const dateFormat = new Intl.DateTimeFormat(language, { dateStyle: "medium", timeStyle: "short" });
      for (const notification of data.notifications) {
        const row = element(list, "li");
        if (notification.title) element(row, "h3", notification.title);
        if (notification.created_at) {
          element(row, "small", dateFormat.format(new Date(notification.created_at)));
        }
        if (notification.body) element(row, "p", notification.body).className = "notification-body";
      }
      return section;
    }

    _renderBilling(main, data, text, language) {
      const lastCheck = data.last_success && new Intl.DateTimeFormat(
        language, { dateStyle: "medium", timeStyle: "short" },
      ).format(new Date(data.last_success));
      element(main, "small", lastCheck ? `${text.lastCheck} ${lastCheck}` : text.noCheck);

      const money = new Intl.NumberFormat(language, { style: "currency", currency: "RUB" });
      const formatMoney = (value) => value !== null && Number.isFinite(Number(value))
        ? money.format(value) : text.unavailable;

      const balances = element(main, "section");
      element(balances, "h3", text.balances);
      if (!data.contracts?.length) {
        element(balances, "p", data.contracts ? text.noContracts : text.contractsUnavailable);
      } else {
        const list = element(balances, "ul");
        for (const contract of data.contracts) {
          const row = element(list, "li");
          row.className = "row";
          element(row, "span", contract.title);
          element(row, "strong", formatMoney(contract.balance));
        }
      }

      const invoices = element(main, "section");
      element(invoices, "h3", text.invoices);
      if (!data.invoices?.length) {
        element(invoices, "p", data.invoices ? text.noInvoices : text.invoicesUnavailable);
      } else {
        const list = element(invoices, "ul");
        const dateFormat = new Intl.DateTimeFormat(language, { dateStyle: "medium" });
        for (const invoice of data.invoices) {
          const item = element(list, "li");
          const row = element(item, "div");
          row.className = "row";
          element(row, "span", invoice.name || text.invoice);
          element(row, "strong", formatMoney(invoice.amount));
          const details = [text[invoice.status]];
          for (const [label, value] of [
            [text.created, invoice.created_at],
            [text.paid, invoice.paid_at],
            [text.blocked, invoice.status === "in_progress" && invoice.block_date],
          ]) {
            if (value) details.push(`${label} ${dateFormat.format(new Date(value))}`);
          }
          element(item, "small", details.join(" · "));
          if (invoice.checkout_url) paymentLink(item, invoice.checkout_url, text.checkout);
        }
      }
      paymentLink(main, data.payment_portal, text.portal);
      return invoices;
    }
  }

  const detailLabels = {
    ru: {
      title: "Услуги и сроки оплаты Уфанет",
      attention: "Требуется внимание",
      recommend: "Рекомендовано пополнить",
      details: "Детали услуг недоступны",
      incomplete: "Рекомендации основаны на доступных данных. Часть детализации недоступна.",
      noAddress: "Адрес не возвращён",
      noMatch: "Для указанного адреса договоры не найдены.",
      period: "Оплаченный период до",
      count: "Договоров",
      balance: "Остаток",
      noServices: "Услуги не указаны",
    },
    en: {
      title: "Ufanet services and paid periods",
      attention: "Needs attention",
      recommend: "Recommended top-up",
      details: "Service details unavailable",
      incomplete: "Recommendations use available data. Some details are unavailable.",
      noAddress: "Address not returned",
      noMatch: "No contracts match the configured address.",
      period: "Paid period ends",
      count: "Contracts",
      balance: "Balance",
      noServices: "No services reported",
    },
  };

  function normalizedAddress(address) {
    return typeof address === "string"
      ? address.normalize("NFC").trim().replace(/\s+/g, " ").replace(/\s*,\s*/g, ",").toLocaleLowerCase()
      : "";
  }

  class UfanetContractDetailsCard extends UfanetAccountCard {
    async _load(force = false) {
      if (this._busy || !this._hass?.user?.is_admin) return;
      const request = ++this._request;
      this._busy = true;
      this._error = false;
      this._render();
      const serviceData = { force };
      if (this._config.config_entry_id) serviceData.config_entry_id = this._config.config_entry_id;
      if (this._config.device_id) serviceData.device_id = this._config.device_id;
      const call = (service, data) => this._hass.callWS({
        type: "call_service",
        domain: "ufanet_intercom",
        service,
        service_data: data,
        return_response: true,
      });
      try {
        const [detailResult, summaryResult] = await Promise.allSettled([
          call("get_contract_details", serviceData),
          call("get_billing", { ...serviceData, page: 1, include_invoices: false }),
        ]);
        if (request !== this._request) return;
        const details = detailResult.status === "fulfilled" ? detailResult.value.response : null;
        const summary = summaryResult.status === "fulfilled" ? summaryResult.value.response : null;
        if (!Array.isArray(details?.contracts) && !Array.isArray(summary?.contracts)) throw Error("Unavailable");
        const rows = new Map((Array.isArray(summary?.contracts) ? summary.contracts : []).filter(row => typeof row?.title === "string")
          .map(row => [row.title, { title: row.title, balance: row.balance, available: false, services: [] }]));
        for (const row of Array.isArray(details?.contracts) ? details.contracts : []) {
          if (typeof row?.title !== "string") continue;
          const previous = rows.get(row.title);
          rows.set(row.title, { ...row, balance: row.balance ?? previous?.balance ?? null });
        }
        const address = normalizedAddress(this._config.address);
        const contracts = [...rows.values()].filter(row => !address || normalizedAddress(row.address) === address);
        const titles = new Set(contracts.map(row => row.title));
        const alerts = new Set((Array.isArray(details?.alerts) ? details.alerts : []).filter(row => titles.has(row?.title)).map(row => row.title));
        this._data = { contracts, alerts, complete: details?.complete === true && Array.isArray(summary?.contracts) && contracts.every(row => row.available) };
      } catch {
        if (request === this._request) this._error = true;
      } finally {
        if (request === this._request) {
          this._busy = false;
          this._render();
        }
      }
    }

    _render() {
      if (!this.isConnected || !this._config || !this._hass) return;
      this._card.replaceChildren();
      const language = this._hass.language?.split("-")[0] === "ru" ? "ru" : "en";
      const text = labels[language], detail = detailLabels[language];
      const main = element(this._card, "main");
      const header = element(main, "header");
      element(header, "h2", this._config.title || detail.title);
      if (!this._hass.user?.is_admin) {
        element(main, "p", text.admin);
        return;
      }
      button(header, this._data ? text.refresh : text.load, () => this._load(Boolean(this._data)), this._busy);
      if (this._busy || this._error) {
        element(main, "p", this._busy ? text.loading : text.error).setAttribute("role", "status");
      }
      const data = this._data;
      if (!data) return;
      if (!data.complete) element(main, "p", detail.incomplete);
      const money = new Intl.NumberFormat(language, { style: "currency", currency: "RUB" });
      const formatMoney = value => value !== null && value !== undefined && value !== "" && Number.isFinite(Number(value))
        ? money.format(Number(value)) : text.unavailable;
      const dateOptions = { dateStyle: "medium", timeStyle: "short" };
      if (this._hass.config?.time_zone) dateOptions.timeZone = this._hass.config.time_zone;
      const date = new Intl.DateTimeFormat(language, dateOptions);
      const needs = contract => Number(contract.recommended) > 0 || data.alerts.has(contract.title);
      const next = contract => Math.min(...(contract.services || []).filter(service => service.status_code === 0 && Number(service.cost) > 0 && Number.isFinite(service.period_end)).map(service => service.period_end));
      const rows = [...data.contracts].sort((a, b) => Number(needs(b)) - Number(needs(a)) || Number(b.available) - Number(a.available) || next(a) - next(b) || a.title.localeCompare(b.title));
      element(main, "h3", `${detail.count}: ${rows.length} · ${detail.attention}: ${rows.filter(needs).length}`);
      if (!rows.length) element(main, "p", this._config.address ? detail.noMatch : text.noContracts);
      const list = element(main, "ul");
      for (const contract of rows) {
        const item = element(list, "li");
        if (needs(contract)) item.className = "payment-attention";
        const row = element(item, "div");
        row.className = "row";
        const info = element(row, "div");
        element(info, "h3", contract.title);
        element(info, "small", contract.address || detail.noAddress);
        element(row, "strong", `${detail.balance}: ${formatMoney(contract.balance)}`);
        if (!contract.available) element(item, "small", detail.details);
        else if (!contract.services?.length) element(item, "small", detail.noServices);
        else for (const service of contract.services) {
          const line = element(item, "div");
          line.className = "row";
          const desc = element(line, "div");
          element(desc, "span", service.name);
          const parts = [service.tariff, service.speed, service.status].filter(Boolean);
          if (parts.length) element(desc, "small", parts.join(" · "));
          if (Number.isFinite(service.period_end)) element(desc, "small", `${detail.period}: ${date.format(new Date(service.period_end * 1000))}`);
          element(line, "strong", formatMoney(service.cost));
        }
        if (Number(contract.recommended) > 0) element(item, "strong", `${detail.recommend}: ${formatMoney(contract.recommended)}`);
        else if (data.alerts.has(contract.title)) element(item, "strong", detail.attention);
      }
      paymentLink(main, "https://my.ufanet.ru/login", text.portal);
    }
  }


  const historyLabels = {
    ru: { title: "История списаний", all: "Все договоры", debits: "Списано", payments: "Пополнено", refunds: "Возвраты", months: "По месяцам", contract: "Договор", operations: "Операции", missing: "Нет данных", partial: "Не все данные доступны; суммы только по полученным операциям.", opening: "Начальный остаток", closing: "Конечный остаток", current: "Текущий месяц неполный", checked: "История обновлена", cached: "Из кэша", charge: "Списание", account: "Начисление", payment: "Пополнение", payback: "Возврат" },
    en: { title: "Balance history", all: "All contracts", debits: "Charges", payments: "Payments", refunds: "Refunds", months: "By month", contract: "Contract", operations: "Operations", missing: "No data", partial: "Some information is unavailable; totals include received records only.", opening: "Opening balance", closing: "Closing balance", current: "Current month is incomplete", checked: "History updated", cached: "Cached", charge: "Charge", account: "Fee", payment: "Payment", payback: "Refund" },
  };

  class UfanetBillingHistoryCard extends UfanetAccountCard {
    _reset() {
      super._reset();
      this._selection = "";
      this._month = "";
    }

    async _load(force = false) {
      if (this._busy || !this._hass?.user?.is_admin) return;
      const request = ++this._request;
      this._busy = true;
      this._error = false;
      this._render();
      const serviceData = { months: 12, force };
      if (this._config.config_entry_id) serviceData.config_entry_id = this._config.config_entry_id;
      if (this._config.device_id) serviceData.device_id = this._config.device_id;
      try {
        const result = await this._hass.callWS({
          type: "call_service", domain: "ufanet_intercom", service: "get_billing_history",
          service_data: serviceData, return_response: true,
        });
        if (request !== this._request) return;
        const data = result.response;
        if (data?.unavailable_reason === "portal_login") {
          this._data = data;
          return;
        }
        if (!Array.isArray(data?.contracts) || !data.months || !data.total) throw Error("Unavailable");
        this._data = data;
        if (!data.contracts.some(row => row.title === this._selection)) this._selection = "";
        if (!Object.hasOwn(data.months, this._month)) this._month = Object.keys(data.months).at(-1) || "";
      } catch {
        if (request === this._request) this._error = true;
      } finally {
        if (request === this._request) { this._busy = false; this._render(); }
      }
    }

    _render() {
      if (!this.isConnected || !this._config || !this._hass) return;
      this._card.replaceChildren();
      const language = this._hass.language?.split("-")[0] === "ru" ? "ru" : "en";
      const text = labels[language], history = historyLabels[language];
      const main = element(this._card, "main"), header = element(main, "header");
      element(header, "h2", this._config.title || history.title);
      if (!this._hass.user?.is_admin) { element(main, "p", text.admin); return; }
      button(header, this._data ? text.refresh : text.load, () => this._load(Boolean(this._data)), this._busy);
      if (this._busy || this._error) element(main, "p", this._busy ? text.loading : text.error).setAttribute("role", "status");
      const data = this._data;
      if (!data) return;
      const money = new Intl.NumberFormat(language, { style: "currency", currency: "RUB" });
      if (data.unavailable_reason === "portal_login") {
        const message = language === "ru"
          ? "Личный кабинет Уфанет не принял данные этой учётной записи. История списаний недоступна."
          : "The Ufanet portal declined this account's login. Balance history is unavailable.";
        element(main, "p", message).setAttribute("role", "status");
        paymentLink(main, "https://my.ufanet.ru/login", text.portal);
        return;
      }
      const format = value => value !== null && value !== undefined && Number.isFinite(Number(value)) ? money.format(Number(value)) : history.missing;
      const date = new Intl.DateTimeFormat(language, { dateStyle: "medium", timeZone: this._hass.config?.time_zone || "UTC" });
      const select = element(main, "select");
      select.setAttribute("aria-label", history.contract);
      element(select, "option", history.all).value = "";
      for (const row of data.contracts) element(select, "option", [row.title,row.address].filter(Boolean).join(" · ")).value = row.title;
      select.value = this._selection;
      select.addEventListener("change", () => { this._selection = select.value; this._render(); });
      const rows = this._selection ? data.contracts.filter(row => row.title === this._selection) : data.contracts;
      if (!data.complete || rows.some(row => !row.available)) element(main, "p", history.partial);
      const total = this._selection ? rows[0] : data.total;
      const fields = [["charges",history.debits], ["payments",history.payments], ["refunds",history.refunds]];
      const totals = element(main, "section");
      for (const [key,label] of fields) element(totals, "h3", label + ": " + format(total?.[key]));
      element(totals, "small", history.current);
      element(main, "h3", history.months);
      const keys = Object.keys(data.months);
      const get = key => this._selection ? rows[0]?.months?.[key] : data.months[key];
      const max = Math.max(1, ...keys.flatMap(key => [Number(get(key)?.charges)||0, Number(get(key)?.payments)||0]));
      const chart = element(main, "ul");
      for (const key of keys) {
        const li = element(chart, "li");
        button(li, key, () => { this._month = key; this._render(); });
        const month = get(key);
        for (const [field,label] of fields.slice(0,2)) {
          element(li, "small", label + ": " + format(month?.[field]));
          if (month?.[field] != null) {
            const bar = element(li, "progress");
            bar.max = max; bar.value = Number(month[field]);
            bar.setAttribute("aria-label", key+" "+label);
            bar.style.width = "100%";
            bar.style.accentColor = field === "charges" ? "var(--warning-color)" : "var(--success-color)";
          }
        }
      }
      element(main, "h3", history.operations+" · "+this._month);
      for (const row of rows) {
        const month = row.months?.[this._month];
        const disclosure = element(main, "details");
        disclosure.open = rows.length === 1;
        element(disclosure, "summary", [row.title,row.address].filter(Boolean).join(" · "));
        if (!month) { element(disclosure, "p", history.missing); continue; }
        element(disclosure, "small", history.opening+": "+format(month.opening)+" · "+history.closing+": "+format(month.closing));
        const list = element(disclosure, "ul");
        for (const op of month.operations || []) {
          const item = element(list, "li"); item.className = "row";
          const title = element(item, "span", op.type === "charge" || op.type === "account" ? (op.title || history[op.type]) : history[op.type]);
          element(title, "small", date.format(new Date(op.date)));
          element(item, "strong", (op.type === "charge" || op.type === "account" ? "−" : "+") + format(op.sum));
        }
      }
      for (const row of rows) {
        element(main, "small", row.title+" · "+history.debits+": "+format(row.charges)+" · "+history.payments+": "+format(row.payments));
      }
      if (data.checked_at) {
        const checked = new Intl.DateTimeFormat(language, { dateStyle: "medium",timeStyle: "short",timeZone:this._hass.config?.time_zone||"UTC" });
        element(main,"small",history.checked+": "+checked.format(new Date(data.checked_at*1000))+(data.cached?" · "+history.cached:""));
      }
    }
  }

  if (!customElements.get(historyTag)) {
    customElements.define(historyTag, UfanetBillingHistoryCard);
    (window.customCards ??= []).push({ type: historyTag, name: "Ufanet balance history" });
  }
  if (!customElements.get(billingTag)) {
    customElements.define(billingTag, class extends UfanetAccountCard {});
    (window.customCards ??= []).push({ type: billingTag, name: "Ufanet bills and payments" });
  }
  if (!customElements.get(detailsTag)) {
    customElements.define(detailsTag, UfanetContractDetailsCard);
    (window.customCards ??= []).push({ type: detailsTag, name: "Ufanet contract service details" });
  }
  if (!customElements.get(notificationsTag)) {
    customElements.define(notificationsTag, class extends UfanetAccountCard {});
    (window.customCards ??= []).push({ type: notificationsTag, name: "Ufanet notifications" });
  }
})();
