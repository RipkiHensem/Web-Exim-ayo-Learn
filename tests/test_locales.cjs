'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const web = path.join(__dirname, '..', 'web');
const read = (name) => fs.readFileSync(path.join(web, name), 'utf8');

function loadInterface(browserLanguage, storedLanguage) {
  let saved = storedLanguage;
  let reloads = 0;
  const buttons = [];
  const document = {
    documentElement: {},
    createElement: () => ({
      attrs: {},
      setAttribute(name, value) { this.attrs[name] = value; },
      addEventListener(name, listener) { this[name] = listener; },
    }),
    querySelectorAll: (selector) => selector === '[data-language-switcher]'
      ? [{ setAttribute() {}, appendChild: (button) => buttons.push(button) }]
      : [],
  };
  const context = vm.createContext({
    document,
    navigator: { language: browserLanguage },
    CustomEvent: class {},
    window: {
      localStorage: { getItem: () => saved, setItem: (key, value) => { saved = value; } },
      dispatchEvent() {},
      location: { reload: () => { reloads++; } },
    },
  });
  const evaluate = (source) => vm.runInContext(source, context);
  evaluate(read('locales.js'));
  evaluate(read('i18n.js'));
  return { evaluate, document, buttons, saved: () => saved, reloads: () => reloads };
}

test('every locale translates the same keys and preserves interpolation placeholders', () => {
  const { evaluate } = loadInterface('id-ID');
  const locales = evaluate('INTERFACE_TEXTS');
  const fields = (text) => Array.from(text.matchAll(/\{\w+\}/g), (match) => match[0]).sort();
  const keys = Object.keys(locales.id).sort();
  assert.deepEqual(Array.from(evaluate('INTERFACE_LANGUAGES.map(({ code }) => code)')).sort(), Object.keys(locales).sort());
  for (const [code, catalog] of Object.entries(locales)) {
    assert.deepEqual(Object.keys(catalog).sort(), keys, code);
    for (const key of keys) {
      assert.ok(catalog[key].trim(), code + ':' + key);
      assert.deepEqual(fields(catalog[key]), fields(locales.id[key]), code + ':' + key);
    }
  }
});

test('Mandarin renders translated labels and sends the Mandarin answer language', () => {
  const { evaluate, document, buttons } = loadInterface('zh-CN');
  evaluate('interfaceLanguage.apply(); interfaceLanguage.renderSwitchers();');
  assert.equal(document.documentElement.lang, 'zh-Hans');
  assert.equal(evaluate('interfaceLanguage.locale'), 'zh-CN');
  assert.equal(evaluate('interfaceLanguage.answerLanguage'), 'zh');
  assert.equal(evaluate("t('app.backendUnavailable')"), '模型暂时不可用。');
  assert.equal(evaluate("t('landing.signIn')"), '登录');
  assert.equal(evaluate("t('app.send')"), '发送');
  assert.equal(evaluate("interfaceLanguage.countryName('China')"), '中国');
  assert.match(evaluate("flagImage('China')"), /#de2910/);
  assert.equal(evaluate("t('landing.tooManyAttempts', { seconds: 3 })"), '尝试次数过多，请在 3 秒后重试。');
  assert.equal(buttons.length, 4);
  const mandarin = buttons.find(({ title }) => title === '简体中文');
  assert.equal(mandarin.attrs['aria-pressed'], 'true');
  assert.equal(mandarin.lang, 'zh-Hans');
});

test('the switcher saves Mandarin and old languages still send their own answer code', () => {
  const { evaluate, buttons, saved, reloads } = loadInterface('en-GB', 'vi');
  evaluate('interfaceLanguage.renderSwitchers()');
  buttons.find(({ title }) => title === '简体中文').click();
  assert.equal(saved(), 'zh');
  assert.equal(reloads(), 1);
  assert.equal(loadInterface('en-GB', saved()).evaluate('interfaceLanguage.code'), 'zh');
  for (const code of ['id', 'en', 'vi']) {
    assert.equal(loadInterface('zh-CN', code).evaluate('interfaceLanguage.answerLanguage'), code);
  }
  assert.equal(loadInterface('fr-FR').evaluate('interfaceLanguage.code'), 'id');
});

test('both pages load the locale catalog before translation and page scripts', () => {
  for (const [page, entry] of [['landing.html', 'landing.js'], ['index.html', 'app.js']]) {
    const scripts = Array.from(read(page).matchAll(/<script\s+src="\/static\/([^"?]+)[^"]*"/g), (match) => match[1]);
    assert.deepEqual(scripts.filter((name) => ['locales.js', 'i18n.js', entry].includes(name)),
      ['locales.js', 'i18n.js', entry], page);
  }
  assert.match(read('app.js'), /language: interfaceLanguage\.answerLanguage,/);
});
