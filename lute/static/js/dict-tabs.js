"use strict";


/**
 * A general lookup button, for images, sentences, etc.
 */
class LookupButton {

  /** State required by the buttons. */
  static TERM_FORM_CONTAINER = null;
  static TERM_DICTS = null;
  static LANG_ID = null;
  static CURRENT_CONTEXT = {};


  /** All LookupButtons created. */
  static all = [];

  constructor(frameName) {
    let createIFrame = function(name) {
      const f = document.createElement("iframe");
      f.name = name;
      f.src = "about:blank";
      f.classList.add("dictframe");
      return f;
    };

    this.dictID = null;
    this.is_active = false;
    this.contentLoaded = false;

    this.frame = createIFrame(frameName);
    this.btn = document.createElement("button");
    this.btn.classList.add("dict-btn");
    this.btn.onclick = () => this.do_lookup();

    LookupButton.all.push(this);
  }

  /** Lookup. *************************/

  do_lookup() {
    throw new Error('Subclasses must override.');
  }

  /** Activate/deact. *************************/

  deactivate() {
    this.is_active = false;
    this.btn.classList.remove("dict-btn-active");
    this.frame.classList.remove("dict-active");
  }

  activate() {
    DictButton.all.forEach(button => button.deactivate());
    this.is_active = true;
    this.btn.classList.add("dict-btn-active");
    this.frame.classList.add("dict-active");
  }

};


/**
 * A general lookup button that's doesn't use dictionaries.
 * For buttons that get info about a term.
 * This content is never cached -- form values may change the search,
 * so it's fine to always reload.
 */
class GeneralLookupButton extends LookupButton {
  constructor(btn_id, btn_textContent, btn_title, btn_className, clickHandler) {
    super(`frame_for_${btn_id}`);

    const b = this.btn;
    b.setAttribute("id", btn_id);
    b.setAttribute("title", btn_title);
    b.textContent = btn_textContent;
    b.classList.add(btn_className);

    this.click_handler = clickHandler;
  }

  do_lookup() {
    this.click_handler(this.frame);
    this.activate();
  }

}  // end GeneralLookupButton


class SentenceLookupButton extends GeneralLookupButton {
  constructor() {
    let handler = function(iframe) {
      const txt = LookupButton.TERM_FORM_CONTAINER.querySelector("#text").value;
      // %E2%80%8B is the zero-width string.  The term is reparsed
      // on the server, so this doesn't need to be sent.
      const t = encodeURIComponent(txt).replaceAll('%E2%80%8B', '');
      const langid = `${LookupButton.LANG_ID ?? 0}`;
      if (langid == '0' || t == '')
        return;
      // Doing lookups by the term text (from the "#text" control) is
      // better than using a term ID, b/c it lets me search for new
      // multi-word terms in existing text, even before those
      // multi-word terms are actually created and saved.  e.g., I can
      // highlight the text "a big thing" and see if that phrase has
      // been used in anything I've read already.
      iframe.setAttribute("src", `/term/sentences/${LookupButton.LANG_ID}/${t}`);
    };

    super("sentences-btn", "Sentences", "See term usage", "dict-sentences-btn", handler);
  }
}


class ImageLookupButton extends GeneralLookupButton {
  constructor() {

    // Parents are in the tagify-managed #parentslist input box.
    let _get_parent_tag_values = function() {
      const pdata = LookupButton.TERM_FORM_CONTAINER.querySelector("#parentslist").value
      if ((pdata ?? '') == '')
        return [];
      return JSON.parse(pdata).map(e => e.value);
    };

    let handler = function(iframe) {
      const text = LookupButton.TERM_FORM_CONTAINER.querySelector("#text").value;
      const lang_id = LookupButton.LANG_ID;
      if (lang_id == null || lang_id == '' || parseInt(lang_id) == 0 || text == null || text == '') {
        alert('Please select a language and enter the term.');
        return;
      }
      let use_text = text;

      // If there is a single parent, use that as the basis of the lookup.
      const parents = _get_parent_tag_values();
      if (parents.length == 1)
        use_text = parents[0];

      const raw_bing_url = 'https://www.bing.com/images/search?q=[LUTE]&form=HDRSC2&first=1&tsc=ImageHoverTitle';
      const binghash = raw_bing_url.replace('https://www.bing.com/images/search?', '');
      const url = `/bing/search_page/${LookupButton.LANG_ID}/${encodeURIComponent(use_text)}/${encodeURIComponent(binghash)}`;

      iframe.setAttribute("src", url);
    };  // end handler

    super("dict-image-btn", null, "Lookup images", "dict-image-btn", handler);
  }
}


class LlmLookupButton extends GeneralLookupButton {
  constructor() {
    let _reader_typography = function() {
      const textItem = document.querySelector("span.textitem");
      const fallback = window.getComputedStyle(document.body);
      const fontSource = textItem ?? document.querySelector("#thetext") ?? document.body;
      const fontStyle = window.getComputedStyle(fontSource);
      const storedLineHeight = localStorage.getItem("paraLineHeight");
      const lineHeight = storedLineHeight || "1.45";
      return {
        fontSize: fontStyle.fontSize || fallback.fontSize || "16px",
        fontFamily: fontStyle.fontFamily || fallback.fontFamily || "Arial, sans-serif",
        lineHeight: lineHeight,
      };
    };

    let _escape_html = function(text) {
      const chars = {
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        "\"": "&quot;",
        "'": "&#039;",
      };
      return `${text ?? ""}`.replace(/[&<>"']/g, (c) => chars[c]);
    };

    let _render_inline_markdown = function(text) {
      let rendered = _escape_html(text);
      rendered = rendered.replace(/`([^`]+)`/g, "<code>$1</code>");
      rendered = rendered.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
      rendered = rendered.replace(/__([^_]+)__/g, "<strong>$1</strong>");
      rendered = rendered.replace(/\*([^*]+)\*/g, "<em>$1</em>");
      rendered = rendered.replace(/_([^_]+)_/g, "<em>$1</em>");
      return rendered;
    };

    let _render_markdown = function(markdown) {
      const lines = `${markdown ?? ""}`.replace(/\r\n/g, "\n").split("\n");
      const html = [];
      let listType = null;
      let inCodeBlock = false;
      let codeLines = [];

      let close_list = function() {
        if (listType != null) {
          html.push(`</${listType}>`);
          listType = null;
        }
      };

      let open_list = function(type) {
        if (listType == type)
          return;
        close_list();
        listType = type;
        html.push(`<${type}>`);
      };

      let close_code_block = function() {
        html.push(`<pre><code>${_escape_html(codeLines.join("\n"))}</code></pre>`);
        inCodeBlock = false;
        codeLines = [];
      };

      lines.forEach((line) => {
        const trimmed = line.trim();

        if (trimmed.startsWith("```")) {
          close_list();
          if (inCodeBlock)
            close_code_block();
          else {
            inCodeBlock = true;
            codeLines = [];
          }
          return;
        }

        if (inCodeBlock) {
          codeLines.push(line);
          return;
        }

        if (trimmed == "") {
          close_list();
          return;
        }

        const heading = trimmed.match(/^(#{1,4})\s+(.+)$/);
        if (heading) {
          close_list();
          const level = heading[1].length + 1;
          html.push(`<h${level}>${_render_inline_markdown(heading[2])}</h${level}>`);
          return;
        }

        const unordered = trimmed.match(/^[-*]\s+(.+)$/);
        if (unordered) {
          open_list("ul");
          html.push(`<li>${_render_inline_markdown(unordered[1])}</li>`);
          return;
        }

        const ordered = trimmed.match(/^\d+\.\s+(.+)$/);
        if (ordered) {
          open_list("ol");
          html.push(`<li>${_render_inline_markdown(ordered[1])}</li>`);
          return;
        }

        const quote = trimmed.match(/^>\s?(.+)$/);
        if (quote) {
          close_list();
          html.push(`<blockquote>${_render_inline_markdown(quote[1])}</blockquote>`);
          return;
        }

        if (/^(-{3,}|\*{3,})$/.test(trimmed)) {
          close_list();
          html.push("<hr>");
          return;
        }

        close_list();
        html.push(`<p>${_render_inline_markdown(line)}</p>`);
      });

      if (inCodeBlock)
        close_code_block();
      close_list();
      return html.join("\n");
    };

    let _write_frame = function(iframe, title, body, is_error = false) {
      const doc = iframe.contentDocument || iframe.contentWindow.document;
      const typography = _reader_typography();
      doc.open();
      doc.write(`<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <style>
    body {
      font-family: ${typography.fontFamily};
      font-size: ${typography.fontSize};
      line-height: ${typography.lineHeight};
      margin: 12px;
      color: #222;
    }
    h1 {
      color: #111;
      font-size: 1em;
      letter-spacing: 0;
      margin: 0 0 0.75rem 0;
      padding-bottom: 0.4rem;
      border-bottom: 1px solid #d7dde5;
    }
    h2, h3, h4, h5 {
      color: #111;
      letter-spacing: 0;
      line-height: 1.25;
      margin: 1rem 0 0.35rem;
    }
    h2 { font-size: 1.25em; }
    h3 { font-size: 1.13em; }
    h4, h5 { font-size: 1em; }
    p { margin: 0 0 0.75rem; }
    ul, ol { margin: 0 0 0.85rem 1.45rem; padding: 0; }
    li { margin: 0.25rem 0; padding-left: 0.15rem; }
    blockquote {
      border-left: 4px solid #68ace0;
      color: #333;
      margin: 0.75rem 0;
      padding: 0.2rem 0 0.2rem 0.8rem;
      background: #f4f9fd;
    }
    code {
      background: #eef2f6;
      border: 1px solid #d9e0e7;
      border-radius: 3px;
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 0.9em;
      padding: 0.05rem 0.25rem;
    }
    pre {
      background: #f6f8fa;
      border: 1px solid #d9e0e7;
      border-radius: 4px;
      margin: 0.85rem 0;
      overflow: auto;
      padding: 0.65rem 0.75rem;
      white-space: pre-wrap;
      word-break: break-word;
    }
    pre code {
      background: transparent;
      border: none;
      padding: 0;
    }
    hr { border: 0; border-top: 1px solid #d7dde5; margin: 1rem 0; }
    strong { color: #111; font-weight: 700; }
    .error { color: #9f1d1d; }
  </style>
</head>
<body class="${is_error ? 'error' : ''}">
  <h1></h1>
  <div id="llm-result"></div>
</body>
</html>`);
      doc.close();
      doc.querySelector("h1").textContent = title;
      doc.querySelector("#llm-result").innerHTML = _render_markdown(body);
    };

    let _set_frame_body = function(iframe, body) {
      const doc = iframe.contentDocument || iframe.contentWindow.document;
      const result = doc.querySelector("#llm-result");
      if (result == null)
        return;
      const nearBottom = doc.documentElement.scrollHeight -
        doc.documentElement.scrollTop -
        doc.documentElement.clientHeight < 40;
      result.innerHTML = _render_markdown(body);
      if (nearBottom)
        doc.documentElement.scrollTop = doc.documentElement.scrollHeight;
    };

    let handler = async function(iframe) {
      if (!LUTE_USER_SETTINGS.llm_lookup_enabled) {
        _write_frame(iframe, "LLM lookup", "LLM lookup is disabled.", true);
        return;
      }

      const textInput = LookupButton.TERM_FORM_CONTAINER?.querySelector("#text");
      const term = (textInput?.value ?? "").replaceAll("\u200b", "").trim();
      if (term == "") {
        _write_frame(iframe, "LLM lookup", "No term is available for lookup.", true);
        return;
      }

      _write_frame(iframe, "LLM lookup", "Loading...");
      const context = LookupButton.CURRENT_CONTEXT ?? {};
      const request = {
        term: term,
        lang_id: LookupButton.LANG_ID,
        sentence: context.sentence ?? "",
        paragraph: context.paragraph ?? "",
      };

      try {
        const resp = await fetch("/read/llm_lookup_stream", {
          method: "POST",
          cache: "no-cache",
          credentials: "same-origin",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify(request)
        });

        if (!resp.ok) {
          const data = await resp.json();
          _write_frame(iframe, "LLM lookup failed", data.error ?? "Unknown error", true);
          return;
        }

        if (resp.body == null) {
          const text = await resp.text();
          _write_frame(iframe, "LLM lookup", text);
          return;
        }

        const reader = resp.body.getReader();
        const decoder = new TextDecoder();
        let fullText = "";
        let done = false;
        while (!done) {
          const readResult = await reader.read();
          done = readResult.done;
          if (readResult.value) {
            fullText += decoder.decode(readResult.value, {stream: !done});
            _set_frame_body(iframe, fullText);
          }
        }

        const tail = decoder.decode();
        if (tail != "") {
          fullText += tail;
          _set_frame_body(iframe, fullText);
        }
        if (fullText.trim() == "") {
          _write_frame(iframe, "LLM lookup failed", "LLM response was empty.", true);
        }
      }
      catch(error) {
        _write_frame(iframe, "LLM lookup failed", error.toString(), true);
      }
    };

    super("dict-llm-btn", "AI", "Contextual LLM lookup", "dict-llm-btn", handler);
  }
}


/**
 * A "dictionary button" to be shown in the UI.
 * Manages display state, loading and caching content.
 *
 * The class *could* be broken up into things like
 * PopupDictButton, EmbeddedDictButton, etc, but no need for that yet.
 */
class DictButton extends LookupButton {

  constructor(dict, frameName) {
    super(frameName);

    this.dictID = LookupButton.TERM_DICTS.indexOf(dict);
    if (this.dictID == -1) {
      console.log(`Error: Dict url ${dict.url} not found (??)`);
      return;
    }

    this.label = (dict.url.length <= 10) ? dict.url : (dict.url.slice(0, 10) + '...');

    // If the URL is a real url, get icon and label.
    let fimg = null;
    try {
      const urlObj = new URL(dict.url);  // Throws if invalid.
      const domain = urlObj.hostname;
      this.label = domain.split("www.").splice(-1)[0];

      fimg = document.createElement("img");
      fimg.classList.add("dict-btn-fav-img");
      const favicon_src = `http://www.google.com/s2/favicons?domain=${domain}`;
      fimg.src = favicon_src;
    }
    catch(err) {}

    this.btn.textContent = this.label;

    // Must prepend after the textContent is set, or it is overwritten/lost.
    if (fimg != null)
      this.btn.prepend(fimg);

    this.btn.setAttribute("title", this.label);

    this.isExternal = (dict.dicttype == "popuphtml");
    if (this.isExternal) {
      const ext_img = document.createElement("img");
      ext_img.classList.add("dict-btn-external-img");
      this.btn.classList.add("dict-btn-external");
      this.btn.appendChild(ext_img);
    }
  }

  /** LOOKUPS *************************/

  do_lookup() {
    const dict = LookupButton.TERM_DICTS[this.dictID];
    if (LookupButton.TERM_FORM_CONTAINER == null || dict == null)
      return;
    const term = LookupButton.TERM_FORM_CONTAINER.querySelector("#text").value;
    if (this.isExternal) {
      this._load_popup(dict.url, term);
    }
    else {
      this._load_frame(dict.url, term);
    }
    this.activate();
  }

  _get_lookup_url(dicturl, term) {
    let ret = dicturl;
    // Terms are saved with zero-width space between each token;
    // remove that for dict searches.
    const zeroWidthSpace = '\u200b';
    const sqlZWS = '%E2%80%8B';
    const cleantext = term.
          replaceAll(zeroWidthSpace, '').
          replace(/\s+/g, ' ');
    const searchterm = encodeURIComponent(cleantext).
          replaceAll(sqlZWS, '');
    ret = ret.replace('[LUTE]', searchterm);
    ret = ret.replace('###', searchterm);  // TODO remove_old_###_placeholder
    return ret;
  }

  _load_popup(url, term) {
    if ((url ?? "") == "")
      return;
    const lookup_url = this._get_lookup_url(url, term);
    let settings = 'width=800, height=600, scrollbars=yes, menubar=no, resizable=yes, status=no'
    if (LUTE_USER_SETTINGS.open_popup_in_new_tab)
      settings = null;
    window.open(lookup_url, 'otherwin', settings);
  }

  _load_frame(dicturl, text) {
    if (this.isExternal || this.dictID == null) {
      return;
    }
    if (this.contentLoaded) {
      console.log(`${this.label} content already loaded.`);
      return;
    }

    let url = this._get_lookup_url(dicturl, text);

    const is_bing_image_search = (dicturl.indexOf('www.bing.com/images') != -1);
    if (is_bing_image_search) {
      // TODO handle_image_lookup_separately: don't mix term lookups with image lookups.
      let use_text = text;
      const binghash = dicturl.replace('https://www.bing.com/images/search?', '');
      url = `/bing/search/${LookupButton.LANG_ID}/${encodeURIComponent(use_text)}/${encodeURIComponent(binghash)}`;
    }

    this.frame.setAttribute("src", url);
    this.contentLoaded = true;
  }

}  // end DictButton


/**
 * Load excess buttons in a separate div.
 */
function _create_dict_dropdown_div(buttons_in_list) {
  // div containing all the buttons_in_list.
  const list_div = document.createElement("div");
  list_div.setAttribute("id", "dict-list-container");
  list_div.classList.add("dict-list-hide");
  buttons_in_list.forEach(button => {
    button.btn.classList.remove("dict-btn");
    button.btn.classList.add("dict-menu-item");
    list_div.appendChild(button.btn);
  });

  // Top level button to show/hide the list.
  const btn = document.createElement("button");
  btn.classList.add("dict-btn", "dict-btn-select");
  btn.innerHTML = "&hellip; &#9660;"
  btn.setAttribute("title", "More dictionaries");
  btn.addEventListener("click", (e) => {
    list_div.classList.toggle("dict-list-hide");
  });

  const menu_div = document.createElement("div");
  menu_div.setAttribute("id", "dict-menu-container");
  menu_div.appendChild(list_div);
  menu_div.appendChild(btn);
  menu_div.addEventListener("mouseleave", () => {
    list_div.classList.add("dict-list-hide");
  });

  return menu_div;
}

/**
 * Create all buttons.
 */
function createLookupButtons(tab_count = 5) {
  let destroy_existing_dictTab_controls = function() {
    document.querySelectorAll(".dict-btn").forEach(item => item.remove())
    document.querySelectorAll(".dictframe").forEach(item => item.remove())
    const el = document.getElementById("dict-menu-container");
    if (el)
      el.remove();
  }
  destroy_existing_dictTab_controls();
  LookupButton.all = [];
  LookupButton.TERM_DICTS = LookupButton.TERM_DICTS ?? [];

  // const dev_hack_add_dicts = Array.from({ length: 5 }, (_, i) => `a${i}`);
  // LookupButton.TERM_DICTS.push(...dev_hack_add_dicts);

  if (tab_count == (LookupButton.TERM_DICTS.length - 1)) {
    // Don't bother making a list with a single item.
    tab_count += 1;
  }

  // Make all DictButtons, which loads LookupButton.all.
  LookupButton.TERM_DICTS.forEach((dict, index) => { new DictButton(dict,`dict${index}`); });
  const tab_buttons = LookupButton.all.slice(0, tab_count);
  const list_buttons = LookupButton.all.slice(tab_count);

  // Add elements to container.
  const container = document.getElementById("dicttabslayout");
  let grid_col_count = tab_buttons.length;
  tab_buttons.forEach(button => container.appendChild(button.btn));
  if (list_buttons.length > 0) {
    const dropdown_div = _create_dict_dropdown_div(list_buttons);
    container.appendChild(dropdown_div);
    grid_col_count += 1;
  }
  if (grid_col_count > 0)
    container.style.gridTemplateColumns = `repeat(${grid_col_count}, minmax(2rem, 8rem))`;

  const first_button = LookupButton.all[0];
  if (first_button) {
    first_button.activate();
    first_button.do_lookup();
  }

  let llm_button = null;
  const static_buttons = [new SentenceLookupButton(), new ImageLookupButton()];
  if (LUTE_USER_SETTINGS.llm_lookup_enabled)
    llm_button = new LlmLookupButton();
  if (llm_button)
    static_buttons.push(llm_button);
  for (let b of static_buttons)
    document.getElementById("dicttabsstatic").appendChild(b.btn);

  if (!first_button && llm_button)
    llm_button.activate();

  const dictframes = document.getElementById("dictframes");
  LookupButton.all.forEach((button) => { dictframes.appendChild(button.frame); });
}


function loadDictionaries() {
  const dictContainer = document.querySelector(".dictcontainer");
  dictContainer.style.display = "flex";
  dictContainer.style.flexDirection = "column";
  LookupButton.all.forEach(button => button.contentLoaded = false);
  const active_button = LookupButton.all.find(button => button.is_active);
  if (active_button) {
    active_button.do_lookup();
  }
}
