(() => {
  const billingTag = "ufanet-billing-card";
  const notificationsTag = "ufanet-notifications-card";
  if (customElements.get(billingTag) && customElements.get(notificationsTag)) return;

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
        previous?.user?.is_admin !== hass.user?.is_admin;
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

    async _load(page) {
      if (this._busy || !this._hass?.user?.is_admin) return;
      const request = ++this._request;
      this._busy = true;
      this._error = false;
      this._render();
      try {
        const serviceData = { page };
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
        () => this._load(this._data?.page ?? 1), this._busy);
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

  if (!customElements.get(billingTag)) {
    customElements.define(billingTag, class extends UfanetAccountCard {});
    (window.customCards ??= []).push({ type: billingTag, name: "Ufanet bills and payments" });
  }
  if (!customElements.get(notificationsTag)) {
    customElements.define(notificationsTag, class extends UfanetAccountCard {});
    (window.customCards ??= []).push({ type: notificationsTag, name: "Ufanet notifications" });
  }
})();
