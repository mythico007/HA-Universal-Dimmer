/* Home Assistant custom panel for button event assignments. */
(() => {
  const EVENTS = ["single_press", "double_press", "triple_press", "before_hold", "hold", "after_hold"];
  const STRINGS = {
    en: {
      title: "Button assignments", circuit: "Circuit", button: "Button", empty: "No circuits are available.",
      loading: "Loading assignments…", load_error: "Could not load assignments.", retry: "Reload",
      select: "Edit", dimming: "Dimming", stop: "Stop dimming", unsupported: "Unsupported event",
      disabled: "Disabled", off: "Disabled action", edit: "Edit assignment", save: "Save",
      inactive: "This circuit is inactive. Button presses do not run actions or dimming. Correct the configuration and activate it in the integration options.",
      cancel: "Cancel", add: "Add service action", remove: "Remove", up: "Move up", down: "Move down",
      service: "Service", entities: "Entity IDs, separated by commas", data: "Service data (JSON object)",
      targets: "Other target fields (JSON object, excluding entity_id)", enabled: "Enabled",
      continue_error: "Continue on error", editor_help: "Only service actions without templates or response variables are supported.",
      fallback: "The Home Assistant action selector is not loaded. Use the service editor below; advanced targets and data use JSON.",
      no_actions: "No actions assigned.", invalid_json: "Enter valid JSON objects for service data and other targets.",
      invalid_service: "Enter a service in domain.service format.",
      unsupported_existing: "This assignment contains unsupported fields or templates. Use the integration's options editor to review and explicitly replace it.",
      conflict: "This assignment changed elsewhere. Reload before editing again.",
      reload_draft: "Reload and discard these edits",
      invalid_actions: "The actions are invalid or conflict with dimming. Nothing was saved.",
      invalid_references: "This active circuit has invalid sources, actions, or references. Nothing was saved; deactivate it in the options to save a draft.",
      unsupported_event: "This button does not support the selected event.",
      invalid_event: "The selected event is invalid.", not_found: "The circuit or button no longer exists.",
      invalid_config: "This circuit has invalid configuration.", legacy_config: "This circuit requires migration before editing.",
      save_error: "Could not save the assignment.", saved: "Saved. The integration reload has been scheduled.",
      single_press: "Single press", double_press: "Double press", triple_press: "Triple press",
      before_hold: "Before hold", hold: "Hold", after_hold: "Release",
    },
    de: {
      title: "Tastenbelegung", circuit: "Schaltung", button: "Taste", empty: "Keine Schaltungen vorhanden.",
      loading: "Zuordnungen werden geladen…", load_error: "Zuordnungen konnten nicht geladen werden.", retry: "Neu laden",
      select: "Bearbeiten", dimming: "Dimmen", stop: "Dimmen stoppen", unsupported: "Nicht unterstütztes Ereignis",
      disabled: "Deaktiviert", off: "Deaktivierte Aktion", edit: "Zuordnung bearbeiten", save: "Speichern",
      inactive: "Diese Schaltung ist inaktiv. Tastendrücke führen keine Aktionen und kein Dimmen aus. Konfiguration korrigieren und in den Integrationsoptionen aktivieren.",
      cancel: "Abbrechen", add: "Dienstaktion hinzufügen", remove: "Entfernen", up: "Nach oben", down: "Nach unten",
      service: "Dienst", entities: "Entitäts-IDs, durch Kommas getrennt", data: "Dienstdaten (JSON-Objekt)",
      targets: "Weitere Zielfelder (JSON-Objekt, ohne entity_id)", enabled: "Aktiv",
      continue_error: "Bei Fehler fortfahren", editor_help: "Nur Dienstaktionen ohne Templates oder Antwortvariablen werden unterstützt.",
      fallback: "Der Home-Assistant-Aktionseditor ist nicht geladen. Der Diensteditor unten verwendet JSON für erweiterte Ziele und Daten.",
      no_actions: "Keine Aktionen zugeordnet.", invalid_json: "Gültige JSON-Objekte für Dienstdaten und weitere Ziele eingeben.",
      invalid_service: "Einen Dienst im Format domain.service eingeben.",
      unsupported_existing: "Diese Zuordnung enthält nicht unterstützte Felder oder Templates. Im Optionseditor prüfen und das Ersetzen ausdrücklich bestätigen.",
      conflict: "Diese Zuordnung wurde zwischenzeitlich geändert. Vor der Bearbeitung neu laden.",
      reload_draft: "Neu laden und diese Änderungen verwerfen",
      invalid_actions: "Die Aktionen sind ungültig oder stehen im Konflikt mit Dimmen. Es wurde nichts gespeichert.",
      invalid_references: "Diese aktive Schaltung hat ungültige Quellen, Aktionen oder Referenzen. Es wurde nichts gespeichert; zum Speichern eines Entwurfs in den Optionen deaktivieren.",
      unsupported_event: "Diese Taste unterstützt das gewählte Ereignis nicht.",
      invalid_event: "Das gewählte Ereignis ist ungültig.", not_found: "Schaltung oder Taste existiert nicht mehr.",
      invalid_config: "Die Konfiguration dieser Schaltung ist ungültig.", legacy_config: "Diese Schaltung muss vor der Bearbeitung migriert werden.",
      save_error: "Die Zuordnung konnte nicht gespeichert werden.", saved: "Gespeichert. Das Neuladen der Integration wurde eingeplant.",
      single_press: "Einfach drücken", double_press: "Doppelt drücken", triple_press: "Dreifach drücken",
      before_hold: "Vor dem Halten", hold: "Halten", after_hold: "Loslassen",
    },
  };
  const clone = (value) => JSON.parse(JSON.stringify(value));
  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);

  class UniversalSmartDimmerMatrix extends HTMLElement {
    constructor() {
      super();
      this.attachShadow({ mode: "open" });
      this._entries = null;
      this._entryId = null;
      this._editing = null;
      this._rows = [];
      this._message = "";
      this._error = false;
      this._busy = false;
    }

    set hass(value) {
      this._hass = value;
      if (this._nativeSelector) this._nativeSelector.hass = value;
      if (this.isConnected && !this._started && value) {
        this._started = true;
        this._load();
      }
    }

    connectedCallback() {
      this.addEventListener("keydown", this._onKeyDown);
      if (this._hass && !this._started) {
        this._started = true;
        this._load();
      }
    }

    disconnectedCallback() {
      this.removeEventListener("keydown", this._onKeyDown);
    }

    _onKeyDown = (event) => {
      if (event.key === "Escape" && this._editing && !this._busy) {
        event.stopPropagation();
        this._cancel();
      }
    };

    _t(key) {
      const language = (this._hass?.language || this._hass?.locale?.language || "en").toLowerCase();
      return (language.startsWith("de") ? STRINGS.de : STRINGS.en)[key] || STRINGS.en[key] || key;
    }

    _el(tag, text, attrs = {}) {
      const element = document.createElement(tag);
      if (text !== null && text !== undefined) element.textContent = text;
      for (const [name, value] of Object.entries(attrs)) element.setAttribute(name, value);
      return element;
    }

    _button(text, handler, label = text) {
      const button = this._el("button", text, { type: "button", "aria-label": label });
      button.addEventListener("click", handler);
      return button;
    }

    async _load(message = "") {
      this._busy = true;
      this._message = this._t("loading");
      this._error = false;
      this._render();
      try {
        this._entries = await this._hass.callWS({ type: "universal_smart_dimmer/matrix/list" });
        if (!this._entries.some((entry) => entry.entry_id === this._entryId)) {
          this._entryId = this._entries[0]?.entry_id || null;
        }
        this._message = message;
      } catch (_error) {
        this._entries = null;
        this._message = this._t("load_error");
        this._error = true;
      }
      this._busy = false;
      this._render();
    }

    _startEdit(entry, button, event) {
      const current = clone(button.event_actions?.[event] || []);
      this._editing = { entryId: entry.entry_id, buttonId: button.button_id, event, expected: current };
      this._editorMode = customElements.get("ha-selector") ? "native" : "fallback";
      this._conflict = false;
      this._draftActions = clone(current);
      this._unsupported = (button._unsupported_events || []).includes(event);
      this._rows = current.map((action) => this._row(action));
      this._message = this._unsupported ? this._t("unsupported_existing") : "";
      this._error = this._unsupported;
      this._render();
      this.shadowRoot.querySelector("#editor-heading")?.focus();
    }

    _row(action) {
      const target = clone(action.target || {});
      const entityIds = target.entity_id;
      delete target.entity_id;
      return {
        original: clone(action),
        service: action.service || action.action || "",
        entities: Array.isArray(entityIds) ? entityIds.join(", ") : (entityIds || ""),
        originalEntities: Array.isArray(entityIds) ? entityIds.join(", ") : (entityIds || ""),
        targets: JSON.stringify(target, null, 2),
        data: JSON.stringify(action.data || {}, null, 2),
        enabled: action.enabled !== false,
        continueError: action.continue_on_error === true,
      };
    }

    _fallbackActions() {
      return this._rows.map((row) => {
        if (!/^[a-z0-9_]+\.[a-z0-9_]+$/.test(row.service.trim())) throw new Error("invalid_service");
        let data;
        let target;
        try {
          data = JSON.parse(row.data);
          target = JSON.parse(row.targets);
        } catch (_error) {
          throw new Error("invalid_json");
        }
        if (!isObject(data) || !isObject(target) || Object.hasOwn(target, "entity_id")) {
          throw new Error("invalid_json");
        }
        const action = clone(row.original);
        delete action.action;
        action.service = row.service.trim();
        if (row.entities === row.originalEntities && Object.hasOwn(row.original.target || {}, "entity_id")) {
          target.entity_id = clone(row.original.target.entity_id);
        } else {
          const entities = row.entities.split(",").map((value) => value.trim()).filter(Boolean);
          if (entities.length) target.entity_id = entities.length === 1 ? entities[0] : entities;
        }
        if (Object.hasOwn(action, "target") || Object.keys(target).length) action.target = target;
        if (Object.hasOwn(action, "data") || Object.keys(data).length) action.data = data;
        if (Object.hasOwn(action, "enabled") || !row.enabled) action.enabled = row.enabled;
        if (Object.hasOwn(action, "continue_on_error") || row.continueError) action.continue_on_error = row.continueError;
        return action;
      });
    }

    async _save() {
      if (this._busy || this._unsupported) return;
      let actions;
      try {
        actions = this._nativeSelector ? this._draftActions : this._fallbackActions();
      } catch (error) {
        this._message = this._t(error.message);
        this._error = true;
        this._render();
        this.shadowRoot.querySelector("[role=alert]")?.focus();
        return;
      }
      this._busy = true;
      this._message = "";
      this._render();
      try {
        await this._hass.callWS({
          type: "universal_smart_dimmer/matrix/save",
          entry_id: this._editing.entryId,
          button_id: this._editing.buttonId,
          event: this._editing.event,
          expected_actions: this._editing.expected,
          actions,
        });
        this._editing = null;
        this._nativeSelector = null;
        await this._load(this._t("saved"));
      } catch (error) {
        this._busy = false;
        this._error = true;
        this._conflict = error.code === "conflict";
        const key = Object.hasOwn(STRINGS.en, error.code) ? error.code : "save_error";
        this._message = this._t(key);
        this._render();
        this.shadowRoot.querySelector("[role=alert]")?.focus();
      }
    }

    _cancel() {
      this._editing = null;
      this._nativeSelector = null;
      this._conflict = false;
      this._message = "";
      this._error = false;
      this._render();
      this.shadowRoot.querySelector("#matrix")?.focus();
    }

    _field(parent, label, element) {
      const wrapper = this._el("label");
      wrapper.append(this._el("span", label), element);
      parent.append(wrapper);
      return element;
    }

    _renderRow(container, row, index) {
      const fieldset = this._el("fieldset");
      fieldset.append(this._el("legend", `${this._t("edit")} ${index + 1}`));
      const service = this._field(fieldset, this._t("service"), this._el("input", null, { list: "services" }));
      service.value = row.service;
      service.addEventListener("input", () => { row.service = service.value; });
      const entities = this._field(fieldset, this._t("entities"), this._el("input"));
      entities.value = row.entities;
      entities.addEventListener("input", () => { row.entities = entities.value; });
      const data = this._field(fieldset, this._t("data"), this._el("textarea", null, { rows: "3" }));
      data.value = row.data;
      data.addEventListener("input", () => { row.data = data.value; });
      const targets = this._field(fieldset, this._t("targets"), this._el("textarea", null, { rows: "2" }));
      targets.value = row.targets;
      targets.addEventListener("input", () => { row.targets = targets.value; });
      for (const [key, label] of [["enabled", "enabled"], ["continueError", "continue_error"]]) {
        const checkbox = this._el("input", null, { type: "checkbox" });
        checkbox.checked = row[key];
        checkbox.addEventListener("change", () => { row[key] = checkbox.checked; });
        this._field(fieldset, this._t(label), checkbox);
      }
      const controls = this._el("div", null, { class: "controls" });
      const move = (offset) => {
        const other = index + offset;
        [this._rows[index], this._rows[other]] = [this._rows[other], this._rows[index]];
        this._render();
        this.shadowRoot.querySelectorAll("fieldset")[other]?.querySelector("input")?.focus();
      };
      const up = this._button(this._t("up"), () => move(-1), `${this._t("up")} ${index + 1}`);
      const down = this._button(this._t("down"), () => move(1), `${this._t("down")} ${index + 1}`);
      up.disabled = index === 0;
      down.disabled = index === this._rows.length - 1;
      controls.append(up, down, this._button(this._t("remove"), () => {
        this._rows.splice(index, 1);
        this._render();
        this.shadowRoot.querySelector("#add-action")?.focus();
      }, `${this._t("remove")} ${index + 1}`));
      fieldset.append(controls);
      container.append(fieldset);
    }

    _renderEditor(root) {
      const editor = this._el("section", null, { "aria-labelledby": "editor-heading" });
      editor.append(this._el("h2", `${this._t("edit")}: ${this._editing.buttonId} / ${this._t(this._editing.event)}`,
        { id: "editor-heading", tabindex: "-1" }));
      editor.append(this._el("p", this._t("editor_help")));
      this._nativeSelector = null;
      if (!this._unsupported && this._editorMode === "native") {
        const native = document.createElement("ha-selector");
        native.hass = this._hass;
        native.selector = { action: {} };
        native.value = this._draftActions.map((action) => {
          const item = clone(action);
          if (!Object.hasOwn(item, "action")) {
            item.action = item.service;
            delete item.service;
          }
          return item;
        });
        native.label = this._t("edit");
        native.addEventListener("value-changed", (event) => {
          this._draftActions = clone(event.detail.value || []);
        });
        this._nativeSelector = native;
        editor.append(native);
      } else if (!this._unsupported) {
        editor.append(this._el("p", this._t("fallback")));
        const services = this._el("datalist", null, { id: "services" });
        for (const [domain, entries] of Object.entries(this._hass?.services || {})) {
          for (const service of Object.keys(entries)) services.append(this._el("option", null, { value: `${domain}.${service}` }));
        }
        editor.append(services);
        if (!this._rows.length) editor.append(this._el("p", this._t("no_actions")));
        this._rows.forEach((row, index) => this._renderRow(editor, row, index));
        const add = this._button(this._t("add"), () => {
          this._rows.push(this._row({ service: "", target: {}, data: {} }));
          this._render();
          this.shadowRoot.querySelector("fieldset:last-of-type input")?.focus();
        });
        add.id = "add-action";
        editor.append(add);
      }
      const controls = this._el("div", null, { class: "controls" });
      const save = this._button(this._t("save"), () => this._save());
      save.id = "save";
      save.disabled = this._busy || this._unsupported;
      const cancel = this._button(this._t("cancel"), () => this._cancel());
      cancel.disabled = this._busy;
      controls.append(save, cancel);
      if (this._conflict) {
        controls.append(this._button(this._t("reload_draft"), () => {
          this._editing = null;
          this._conflict = false;
          this._load();
        }));
      }
      editor.append(controls);
      root.append(editor);
    }

    _render() {
      const root = this.shadowRoot;
      root.replaceChildren();
      const style = document.createElement("style");
      style.textContent = `
        :host{display:block;color:var(--primary-text-color,#202124);background:var(--primary-background-color,#fff);padding:1rem}
        h1{font-size:1.5rem} h2{font-size:1.2rem} label{display:block;margin:.75rem 0}
        label span{display:block;font-weight:600;margin-bottom:.3rem}
        input:not([type=checkbox]),textarea,select{box-sizing:border-box;max-width:100%;width:100%;padding:.5rem}
        button{cursor:pointer;padding:.55rem;margin:.2rem} button:disabled{cursor:not-allowed}
        button:focus-visible,input:focus-visible,textarea:focus-visible,select:focus-visible{outline:3px solid var(--primary-color,#03a9f4);outline-offset:2px}
        .scroll{overflow-x:auto} table{border-collapse:collapse;min-width:50rem;width:100%}
        th,td{border:1px solid var(--divider-color,#aaa);padding:.35rem;text-align:left;vertical-align:top}
        td button{width:100%;min-height:3rem;text-align:left;white-space:normal}
        fieldset{margin:1rem 0;border:1px solid var(--divider-color,#aaa)} .controls{display:flex;flex-wrap:wrap;gap:.3rem}
        [role=alert]{color:var(--error-color,#b00020)} section{margin-top:1rem}
      `;
      root.append(style, this._el("h1", this._t("title")));
      if (this._message) {
        root.append(this._el("p", this._message, {
          role: this._error ? "alert" : "status", tabindex: "-1", "aria-live": "polite",
        }));
      }
      if (!this._entries) {
        if (!this._busy) root.append(this._button(this._t("retry"), () => this._load()));
        return;
      }
      if (!this._entries.length) {
        root.append(this._el("p", this._t("empty")));
        root.append(this._button(this._t("retry"), () => this._load()));
        return;
      }
      const select = this._el("select");
      select.disabled = Boolean(this._editing || this._busy);
      for (const entry of this._entries) {
        const option = this._el("option", entry.title, { value: entry.entry_id });
        option.selected = entry.entry_id === this._entryId;
        select.append(option);
      }
      select.addEventListener("change", () => { this._entryId = select.value; this._message = ""; this._render(); });
      this._field(root, this._t("circuit"), select);
      const entry = this._entries.find((item) => item.entry_id === this._entryId);
      if (!entry) return;
      if (entry.error || entry.disabled) {
        root.append(this._el("p", this._t(entry.error || "disabled"), { role: "alert" }));
        root.append(this._button(this._t("retry"), () => this._load()));
        return;
      }
      if (entry.active === false) {
        root.append(this._el("p", this._t("inactive"), { role: "status" }));
      }
      const scroll = this._el("div", null, { class: "scroll" });
      const table = this._el("table", null, { id: "matrix", tabindex: "-1", "aria-label": this._t("title") });
      const head = this._el("tr");
      head.append(this._el("th", this._t("button"), { scope: "col" }));
      for (const event of EVENTS) head.append(this._el("th", this._t(event), { scope: "col" }));
      table.append(this._el("thead"));
      table.tHead.append(head);
      const body = this._el("tbody");
      for (const button of entry.buttons) {
        const row = this._el("tr");
        row.append(this._el("th", button.name, { scope: "row" }));
        for (const event of EVENTS) {
          const actions = button.event_actions?.[event] || [];
          const names = actions.map((action) => `${action.alias || action.service || action.action || "?"}${action.enabled === false ? ` (${this._t("off")})` : ""}`);
          if (button.dimming && event === "hold") names.unshift(this._t("dimming"));
          if (button.dimming && event === "after_hold") names.unshift(this._t("stop"));
          if (button.available_events?.length && !button.available_events.includes(event)) names.unshift(this._t("unsupported"));
          const label = `${this._t("select")}: ${button.name}, ${this._t(event)}${names.length ? `, ${names.join(", ")}` : ""}`;
          const cell = this._el("td");
          const edit = this._button(names.join(", ") || "—", () => this._startEdit(entry, button, event), label);
          edit.disabled = Boolean(this._editing || this._busy);
          cell.append(edit);
          row.append(cell);
        }
        body.append(row);
      }
      table.append(body);
      scroll.append(table);
      root.append(scroll);
      if (this._editing) this._renderEditor(root);
    }
  }

  if (!customElements.get("universal-smart-dimmer-matrix")) {
    customElements.define("universal-smart-dimmer-matrix", UniversalSmartDimmerMatrix);
  }
})();
