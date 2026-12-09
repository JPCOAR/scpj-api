'use strict';

/**
 * J-STAGE API 連携モジュール
 *
 * インターフェース定義:
 *   引数: issn(string), since(ISO8601 string | null), cfg(object)
 *   戻り値: { [fieldName]: value } | null
 *
 * --- J-STAGE WebAPI 仕様メモ（ご利用マニュアル Ver.2.0 / 2026-03-26） ---
 * エンドポイント: https://api.jstage.jst.go.jp/searchapi/do
 * サービス番号  : service=1（資料検索結果取得）
 * ISSNパラメータ: issn={Online ISSN / Print ISSN / ISSN-L}（XXXX-XXXX 形式・完全一致）
 * レスポンス形式: XML（Atom形式）
 *
 * 注意: ioapolicystatus / ioapolicypermission / ioapolicymethods は「検索条件」の
 *       リクエストパラメータであり、レスポンスには含まれない。
 *       即時OA情報はレスポンスの以下の文字列要素で返る:
 *         immediate_oa_policy_status        : "Immediate OA Policy Supported" / "Immediate OA Policy Not Supported" / 空
 *         immediate_oa_policy_method        : "Free access" / "Open access" / "Hybrid OA" / 空
 *         immediate_selfarchiving_permission: "Permitted" / "Not Permitted" / 空
 *         embargo_period                    : "None" / "6 months or less" / "12 months or less" / 空 など
 *         oapolicy_url / apc_maximum_amount / apc_url / access_type
 *
 * result/status:
 *   0       : 正常
 *   ERR_001 : 収録なし（J-STAGEに登録されていない）
 *   ERR_013 : その他エラー
 *
 * 返却オブジェクトのパス構造（resolveFieldPath のドット記法に対応）:
 *   material_title.en     : 誌名（英語）
 *   material_title.ja     : 誌名（日本語）
 *   publisher.name.en     : 発行者名（英語）
 *   publisher.name.ja     : 発行者名（日本語）
 *   publisher.url.ja      : 発行者URL
 *   cdjournal             : J-STAGE ジャーナルコード（例: hpi1972）
 *   prism:issn            : Print ISSN（ハイフンなし）
 *   prism:eIssn           : Electronic ISSN（ハイフンなし）
 *   access_type           : 認証種別（"Open access" / "Free access" / "Partially free access" 等）
 *
 *   --- 即時OA情報（J-STAGE の生の値。未登録は null） ---
 *   immediate_oa_policy_status / immediate_oa_policy_method /
 *   immediate_selfarchiving_permission / embargo_period /
 *   oapolicy_url / apc_maximum_amount / apc_url
 *
 *   --- 即時OA情報（SCPJ の表記に変換済み。未登録・判定不能は null） ---
 *   ioa_supported         : 即時OA対応 "TRUE" / 非対応 "FALSE"
 *   ioa_oa_type           : OA種別（"フルOAモデル" / "ハイブリッドモデル" / "その他（OAタイプ備考参照）"）
 *   ioa_oa_type_notes     : OA種別備考（Free access の場合のみ "フリーアクセス"）
 *   ioa_location_ir_ok    : 機関リポジトリ等への即時公開 "OK" / "不可"
 *   ioa_embargo_months    : 出版社版のエンバーゴ月数（即時公開 "Permitted" → "0"、それ以外は null。embargo_period は使わない）
 *   ioa_policy_url        : OAポリシーのURL（oapolicy_url と同じ）
 */

const xml2js = require('xml2js');
const { fetchWithRetry } = require('./opf');

/**
 * xml2js の要素値を文字列にする（空要素・属性付き要素・未定義は ''）
 * @param {*} v
 * @returns {string}
 */
function text(v) {
  if (v == null) return '';
  if (typeof v === 'string') return v.trim();
  if (typeof v === 'object' && typeof v._ === 'string') return v._.trim();
  return '';
}

/** 空文字を null に寄せる（マッピング側で「値なし」として扱わせるため） */
function orNull(s) {
  return s === '' ? null : s;
}

/**
 * immediate_oa_policy_status → "TRUE" / "FALSE" / null
 * @param {string} status
 */
function deriveSupported(status) {
  const s = status.toLowerCase();
  if (s === 'immediate oa policy supported') return 'TRUE';
  if (s === 'immediate oa policy not supported') return 'FALSE';
  return null;
}

/**
 * immediate_oa_policy_method → SCPJ の OAType / OAType_Notes
 * @param {string} method
 * @returns {{ oaType: string|null, oaTypeNotes: string|null }}
 */
function deriveOaTypeFields(method) {
  const m = method.toLowerCase();
  if (m === 'free access') return { oaType: 'その他（OAタイプ備考参照）', oaTypeNotes: 'フリーアクセス' };
  if (m === 'open access') return { oaType: 'フルOAモデル', oaTypeNotes: null };
  if (m === 'hybrid oa' || m === 'hybrid open access') return { oaType: 'ハイブリッドモデル', oaTypeNotes: null };
  return { oaType: null, oaTypeNotes: null };
}

/**
 * immediate_selfarchiving_permission → "OK" / "不可" / null
 * "Not Permitted" も "permitted" を含むため、部分一致ではなく完全一致で判定する
 * @param {string} permission
 */
function deriveLocationIrOk(permission) {
  const p = permission.toLowerCase();
  if (p === 'permitted') return 'OK';
  if (p === 'not permitted') return '不可';
  return null;
}

/**
 * 出版社版の機関リポジトリ等へのエンバーゴ月数 → "0" / null
 *
 * immediate_selfarchiving_permission が "Permitted"（即時公開可）なら 0 か月とする。
 * embargo_period は使わない。実データでは "Permitted" なのに 6〜24 か月、
 * "Not Permitted" なのに "None" の誌があり、機関リポジトリへの公開猶予ではなく
 * J-STAGE 上の無料公開までの期間と考えられるため。
 * @param {string} permission
 */
function deriveEmbargoMonths(permission) {
  return permission.toLowerCase() === 'permitted' ? '0' : null;
}

/**
 * J-STAGE からジャーナル情報を取得する
 * @param {string} issn
 * @param {string|null} since - ISO8601 形式の日時（差分取得用、現在未使用）
 * @param {object} cfg - config オブジェクト
 * @returns {Promise<object|null>}
 */
async function fetchJstageData(issn, since, cfg) {
  const base = cfg['JSTAGE_API_BASE_URL'] || 'https://api.jstage.jst.go.jp/searchapi/do';
  const url = `${base}?service=1&issn=${encodeURIComponent(issn)}`;
  try {
    const res = await fetchWithRetry(url);
    if (!res.ok) return null;
    const xml = await res.text();
    return await parseJstageXml(xml);
  } catch {
    return null;
  }
}

/**
 * service=1 のレスポンス XML を返却オブジェクトに変換する
 * @param {string} xml
 * @returns {Promise<object|null>}
 */
async function parseJstageXml(xml) {
  const parsed = await xml2js.parseStringPromise(xml, { explicitArray: false, trim: true });
  const status = parsed?.feed?.result?.status;
  if (status !== '0') return null;
  const entry = parsed?.feed?.entry;
  if (!entry) return null;
  const entries = Array.isArray(entry) ? entry : [entry];
  const first = entries[0];
  // prism:issn / prism:eIssn は最新号にない場合があるため全エントリを走査して最初に見つかった値を使用
  const issnEntry = entries.find(e => text(e?.['prism:issn'])) || first;
  const eissnEntry = entries.find(e => text(e?.['prism:eIssn'])) || first;

  const ioaStatus     = text(first?.immediate_oa_policy_status);
  const ioaMethod     = text(first?.immediate_oa_policy_method);
  const ioaPermission = text(first?.immediate_selfarchiving_permission);
  const embargoPeriod = text(first?.embargo_period);
  const oapolicyUrl   = text(first?.oapolicy_url);

  const { oaType, oaTypeNotes } = deriveOaTypeFields(ioaMethod);
  const pissn = text(issnEntry?.['prism:issn']);
  const eissn = text(eissnEntry?.['prism:eIssn']);

  return {
    material_title: {
      en: text(first?.material_title?.en),
      ja: text(first?.material_title?.ja),
    },
    publisher: {
      name: {
        en: text(first?.publisher?.name?.en),
        ja: text(first?.publisher?.name?.ja),
      },
      url: {
        ja: text(first?.publisher?.url?.ja),
      },
    },
    cdjournal: text(first?.cdjournal),
    'prism:issn':  pissn ? pissn.replace(/-/g, '') : null,
    'prism:eIssn': eissn ? eissn.replace(/-/g, '') : null,
    access_type: orNull(text(first?.access_type)),

    // 即時OA情報（生の値）
    immediate_oa_policy_status:         orNull(ioaStatus),
    immediate_oa_policy_method:         orNull(ioaMethod),
    immediate_selfarchiving_permission: orNull(ioaPermission),
    embargo_period:                     orNull(embargoPeriod),
    oapolicy_url:                       orNull(oapolicyUrl),
    apc_maximum_amount:                 orNull(text(first?.apc_maximum_amount)),
    apc_url:                            orNull(text(first?.apc_url)),

    // 即時OA情報（SCPJ 表記に変換済み）
    ioa_supported:      deriveSupported(ioaStatus),
    ioa_oa_type:        oaType,
    ioa_oa_type_notes:  oaTypeNotes,
    ioa_location_ir_ok: deriveLocationIrOk(ioaPermission),
    ioa_embargo_months: deriveEmbargoMonths(ioaPermission),
    ioa_policy_url:     orNull(oapolicyUrl),
  };
}

module.exports = {
  fetchJstageData,
  parseJstageXml,
  deriveOaTypeFields,
  deriveLocationIrOk,
  deriveEmbargoMonths,
  deriveSupported,
};
