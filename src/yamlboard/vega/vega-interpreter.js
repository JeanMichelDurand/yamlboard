(() => {
const { isString, error, isFunction, ascending, isArray, DisallowedObjectProperties, hasOwnProperty, isBlockedValue } = vega;

function adjustSpatial (item, encode, swap) {
  let t;
  if (encode.x2) {
    if (encode.x) {
      if (swap && item.x > item.x2) {
        t = item.x;
        item.x = item.x2;
        item.x2 = t;
      }
      item.width = item.x2 - item.x;
    } else {
      item.x = item.x2 - (item.width || 0);
    }
  }
  if (encode.xc) {
    item.x = item.xc - (item.width || 0) / 2;
  }
  if (encode.y2) {
    if (encode.y) {
      if (swap && item.y > item.y2) {
        t = item.y;
        item.y = item.y2;
        item.y2 = t;
      }
      item.height = item.y2 - item.y;
    } else {
      item.y = item.y2 - (item.height || 0);
    }
  }
  if (encode.yc) {
    item.y = item.yc - (item.height || 0) / 2;
  }
}

var Constants = {
  NaN: NaN,
  E: Math.E,
  LN2: Math.LN2,
  LN10: Math.LN10,
  LOG2E: Math.LOG2E,
  LOG10E: Math.LOG10E,
  PI: Math.PI,
  SQRT1_2: Math.SQRT1_2,
  SQRT2: Math.SQRT2,
  MIN_VALUE: Number.MIN_VALUE,
  MAX_VALUE: Number.MAX_VALUE
};

var Ops = {
  '*': (a, b) => a * b,
  '+': (a, b) => a + b,
  '-': (a, b) => a - b,
  '/': (a, b) => a / b,
  '%': (a, b) => a % b,
  '>': (a, b) => a > b,
  '<': (a, b) => a < b,
  '<=': (a, b) => a <= b,
  '>=': (a, b) => a >= b,
  '==': (a, b) => a == b,
  '!=': (a, b) => a != b,
  '===': (a, b) => a === b,
  '!==': (a, b) => a !== b,
  '&': (a, b) => a & b,
  '|': (a, b) => a | b,
  '^': (a, b) => a ^ b,
  '<<': (a, b) => a << b,
  '>>': (a, b) => a >> b,
  '>>>': (a, b) => a >>> b
};

var Unary = {
  '+': a => +a,
  '-': a => -a,
  '~': a => ~a,
  '!': a => !a
};

const ArrayProto = Array.prototype;
const StringProto = String.prototype;
const TypedArrayProto = Object.getPrototypeOf(Uint8Array.prototype);
const regexpExec = RegExp.prototype.exec;
const regexpSource = Object.getOwnPropertyDescriptor(RegExp.prototype, 'source').get;

// check RegExp internal slot
function isRealRegExp(v) {
  if (!v || typeof v !== 'object' || v === RegExp.prototype) return false;
  try {
    regexpSource.call(v);
    return true;
  } catch {
    return false;
  }
}
function assertRegExp(v, name) {
  if (!isRealRegExp(v)) error('Please pass a string or RegExp argument to ' + name + '.');
  return v;
}
function arrayProto(seq) {
  if (isArray(seq)) return ArrayProto;
  if (ArrayBuffer.isView(seq) && !(seq instanceof DataView)) return TypedArrayProto;
  error('Expected an array or typed array argument.');
}
function sequenceProto(seq) {
  return isString(seq) ? StringProto : arrayProto(seq);
}
const datetime = (yearOrTimestring, m = 0, d = 1, H = 0, M = 0, S = 0, ms = 0) => isString(yearOrTimestring) ? new Date(yearOrTimestring) : new Date(yearOrTimestring, m, d, H, M, S, ms);
var Functions = {
  // math functions
  isNaN: Number.isNaN,
  isFinite: Number.isFinite,
  abs: Math.abs,
  acos: Math.acos,
  asin: Math.asin,
  atan: Math.atan,
  atan2: Math.atan2,
  ceil: Math.ceil,
  cos: Math.cos,
  exp: Math.exp,
  floor: Math.floor,
  hypot: Math.hypot,
  log: Math.log,
  max: Math.max,
  min: Math.min,
  pow: Math.pow,
  random: Math.random,
  round: Math.round,
  sin: Math.sin,
  sqrt: Math.sqrt,
  tan: Math.tan,
  clamp: (a, b, c) => Math.max(b, Math.min(c, a)),
  // date functions
  now: Date.now,
  utc: Date.UTC,
  datetime: datetime,
  date: d => new Date(d).getDate(),
  day: d => new Date(d).getDay(),
  year: d => new Date(d).getFullYear(),
  month: d => new Date(d).getMonth(),
  hours: d => new Date(d).getHours(),
  minutes: d => new Date(d).getMinutes(),
  seconds: d => new Date(d).getSeconds(),
  milliseconds: d => new Date(d).getMilliseconds(),
  time: d => new Date(d).getTime(),
  timezoneoffset: d => new Date(d).getTimezoneOffset(),
  utcdate: d => new Date(d).getUTCDate(),
  utcday: d => new Date(d).getUTCDay(),
  utcyear: d => new Date(d).getUTCFullYear(),
  utcmonth: d => new Date(d).getUTCMonth(),
  utchours: d => new Date(d).getUTCHours(),
  utcminutes: d => new Date(d).getUTCMinutes(),
  utcseconds: d => new Date(d).getUTCSeconds(),
  utcmilliseconds: d => new Date(d).getUTCMilliseconds(),
  // sequence functions
  length: x => x.length,
  join: (seq, ...args) => arrayProto(seq).join.apply(seq, args),
  indexof: (seq, ...args) => sequenceProto(seq).indexOf.apply(seq, args),
  lastindexof: (seq, ...args) => sequenceProto(seq).lastIndexOf.apply(seq, args),
  slice: (seq, ...args) => sequenceProto(seq).slice.apply(seq, args),
  reverse: seq => {
    const proto = arrayProto(seq);
    return proto.reverse.call(proto.slice.call(seq));
  },
  sort: seq => {
    const proto = arrayProto(seq);
    return proto.sort.call(proto.slice.call(seq), ascending);
  },
  // string functions
  parseFloat: parseFloat,
  parseInt: parseInt,
  upper: x => String(x).toUpperCase(),
  lower: x => String(x).toLowerCase(),
  substring: (s, ...args) => StringProto.substring.apply(String(s), args),
  split: (str, sep, limit) => String(str).split(
  // clone RegExp to ignore own properties
  sep === undefined || isString(sep) ? sep : new RegExp(assertRegExp(sep, 'split')), limit),
  replace: (str, pattern, repl) => {
    if (isFunction(repl)) error('Function argument passed to replace.');
    // clone RegExp to ignore own properties
    return String(str).replace(isString(pattern) ? pattern : new RegExp(assertRegExp(pattern, 'replace')), repl);
  },
  trim: x => String(x).trim(),
  // Base64 encode/decode
  // Convert binary string to base64-encoded ascii
  btoa: x => btoa(x),
  // Convert base64-encoded ascii to binary string
  atob: x => atob(x),
  // URI encoding
  encodeURIComponent: x => encodeURIComponent(x),
  // regexp functions
  regexp: (pattern, flags) => {
    const p = isString(pattern) ? pattern : assertRegExp(pattern, 'regexp');
    if (flags !== undefined && !isString(flags)) {
      error('Please pass a string flags argument to regexp.');
    }
    return new RegExp(p, flags);
  },
  test: (pattern, str) => {
    if (isString(pattern)) return regexpExec.call(new RegExp(pattern), str) !== null;
    assertRegExp(pattern, 'test');
    return regexpExec.call(typeof pattern.lastIndex === 'number' ? pattern : new RegExp(pattern), str) !== null;
  }
};

const nullProto = obj => Object.assign(Object.create(null), obj);
const EventFunctions = ['item', 'group', 'xy', 'x', 'y'];
const ConstantMap = nullProto(Constants);
const OpMap = nullProto(Ops);
const UnaryMap = nullProto(Unary);
const FunctionMap = nullProto(Functions);
function reportBlocked(kind, name) {
  // eslint-disable-next-line no-console
  console.error(`Prevented interpretation of ${kind} "${name}" which could lead to insecure code execution`);
}
function checkValue(v, kind, name) {
  if (isBlockedValue(v)) {
    reportBlocked(kind, name);
    return;
  }
  return v;
}
const Visitors = nullProto({
  // global and sticky regexps carry lastIndex across calls, so hand out a
  // fresh instance per evaluation, as the generated code path does
  Literal: ($, n) => n.regex && n.value && (n.value.global || n.value.sticky) ? new RegExp(n.regex.pattern, n.regex.flags) : checkValue(n.value, 'literal', n.raw),
  Identifier: ($, n) => {
    const id = n.name;
    if ($.memberDepth > 0) return id;
    const v = id === 'datum' ? $.datum : id === 'event' ? $.event : id === 'item' ? $.item : id in ConstantMap ? ConstantMap[id] : $.params && hasOwnProperty($.params, '$' + id) ? $.params['$' + id] : undefined;
    return checkValue(v, 'identifier', id);
  },
  MemberExpression: ($, n) => {
    const d = !n.computed,
      o = $(n.object);
    if (d) $.memberDepth += 1;
    const p = $(n.property);
    if (d) $.memberDepth -= 1;
    return checkValue(o[p], 'member', p);
  },
  CallExpression: ($, n) => {
    const args = n.arguments;
    let name = n.callee && n.callee.name;
    if (!isString(name)) {
      error('Unrecognized function: ' + name);
    }

    // handle special internal functions used by encoders
    // re-route to corresponding standard function
    if (name.startsWith('_')) {
      name = name.slice(1);
    }

    // special case "if" due to conditional evaluation of branches
    if (name === 'if') {
      return $(args[0]) ? $(args[1]) : $(args[2]);
    }
    const f = $.fn[name];
    const fn = isFunction(f) && f !== Object.prototype[name] ? f : FunctionMap[name];
    if (!isFunction(fn)) {
      error('Unrecognized function: ' + name);
    }
    return checkValue(fn.apply($.fn, args.map($)), 'call', name);
  },
  ArrayExpression: ($, n) => n.elements.map($),
  BinaryExpression: ($, n) => {
    const op = OpMap[n.operator];
    if (!op) error('Unsupported operator: ' + n.operator);
    return op($(n.left), $(n.right));
  },
  UnaryExpression: ($, n) => {
    const op = UnaryMap[n.operator];
    if (!op) error('Unsupported operator: ' + n.operator);
    return op($(n.argument));
  },
  ConditionalExpression: ($, n) => $(n.test) ? $(n.consequent) : $(n.alternate),
  LogicalExpression: ($, n) => {
    if (n.operator === '&&') return $(n.left) && $(n.right);
    if (n.operator === '||') return $(n.left) || $(n.right);
    error('Unsupported operator: ' + n.operator);
  },
  ObjectExpression: ($, n) => n.properties.reduce((o, p) => {
    $.memberDepth += 1;
    const k = $(p.key);
    $.memberDepth -= 1;
    const v = $(p.value);
    if (DisallowedObjectProperties.has(k)) {
      reportBlocked('property', k);
    } else {
      o[k] = v;
    }
    return o;
  }, {})
});
function interpret (ast, fn, params, datum, event, item) {
  const $ = n => {
    const visit = n && Visitors[n.type];
    if (!visit) {
      error('Unsupported AST node: ' + (n && n.type));
    }
    return visit($, n);
  };
  $.memberDepth = 0;
  $.fn = Object.create(fn);
  $.params = params;
  $.datum = datum;
  $.event = event;
  $.item = item;

  // route event functions to annotated vega event context
  EventFunctions.forEach(f => $.fn[f] = (...args) => event.vega[f](...args));
  return $(ast);
}

var expression = {
  /**
   * Parse an expression used to update an operator value.
   */
  operator(ctx, expr) {
    const ast = expr.ast,
      fn = ctx.functions;
    return _ => interpret(ast, fn, _);
  },
  /**
   * Parse an expression provided as an operator parameter value.
   */
  parameter(ctx, expr) {
    const ast = expr.ast,
      fn = ctx.functions;
    return (datum, _) => interpret(ast, fn, _, datum);
  },
  /**
   * Parse an expression applied to an event stream.
   */
  event(ctx, expr) {
    const ast = expr.ast,
      fn = ctx.functions;
    return event => interpret(ast, fn, undefined, undefined, event);
  },
  /**
   * Parse an expression used to handle an event-driven operator update.
   */
  handler(ctx, expr) {
    const ast = expr.ast,
      fn = ctx.functions;
    return (_, event) => {
      const datum = event.item && event.item.datum;
      return interpret(ast, fn, _, datum, event);
    };
  },
  /**
   * Parse an expression that performs visual encoding.
   */
  encode(ctx, encode) {
    const {
        marktype,
        channels
      } = encode,
      fn = ctx.functions,
      swap = marktype === 'group' || marktype === 'image' || marktype === 'rect';
    return (item, _) => {
      const datum = item.datum;
      let m = 0,
        v;
      for (const name in channels) {
        v = interpret(channels[name].ast, fn, _, datum, undefined, item);
        if (item[name] !== v) {
          item[name] = v;
          m = 1;
        }
      }
      if (marktype !== 'rule') {
        adjustSpatial(item, channels, swap);
      }
      return m;
    };
  }
};

self.vegaInterpreter = expression;
})();
