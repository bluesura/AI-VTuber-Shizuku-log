# v3.4.8

- `references/page-timeline.md` §3 に以下を明記（年表全文135行の実変換レビューに基づく調整）。
  - **`<br />` と `<ref>` の配置基準**：文ごとに出典が分かれる場合は各文の直後に置き、共通の出典で複数文を支える場合はセル末尾にまとめる。
  - **セル内全文章の用言止め統一**：1文目・中間文・最終文を問わず用言止め（常体）で統一する。
  - **`<br />` の上限**：話題が明確に分かれる場合は最大2回まで許容する。
- `SKILL.md` §3-0-1 を追加し、AIエージェント・UI差を踏まえた **Wikitext のエスケープ回避出力方針** と、**`<ref>` 抽出正規表現の自己終了タグ優先ルール**（`<ref[^>/]*/>|<ref[^>]*>.*?</ref>`）を明記。
- `SKILL.md`・`README.md` のバージョン表記を `v3.4.8` に更新。

# v3.4.7

- `references/page-timeline.md` を年表の一次資料DB化・2列テーブル化に合わせて改定。
  - **一次資料DB方針（遵守事項）**：地の文は客観・ドライな一次資料DBに一貫させ、しずくらしさや物語性は「しずくの実発言の引用（「 」）」と「1〜2文の短い文脈補足」に限定することを明記。
  - **2列テーブル形式（`日付（JST）`｜`出来事`）**：箇条書きから移行。種別ラベル列は付けない（複合的な出来事でのAI間分類ブレ・ノイズ防止のため）。
  - **長いエントリの2層構造（Bプラン）**：1文目（40〜60字目安）で「何が起きたか」を言い切り、経緯・引用・オチが続く場合は `<br />` で改行して2文目以降に記述。
  - **文末ルールの完全統一**：体言止めの許容を削除し、全項目を用言止め（常体：`〜した。` `〜された。` 等）に統一。
  - **冒頭リード文とインライン `<ref>` 維持**：`[[動画・配信]]`・`[[メディア露出]]` との役割分担と末尾「世代ごとの歩み」への案内を置くこと、LDR（`<references>`側定義）には移行しないことを明記。
- `SKILL.md` §3-0 に Fandom（MediaWiki）の**自動目次（TOC）**前提を追加（手動目次は原則不要）。
- `SKILL.md`・`README.md` のバージョン表記を `v3.4.7` に更新。

# v3.4.6

- `references/external-wikis-sync.md` §3（定期監視候補）の**ナムウィキ（Namuwiki / 나무위키）**行に、親記事 `인공지능 버츄얼 유튜버` の二層構造（海外の起点・超大手＋韓国国内史）を踏まえた方針（一覧への積極追記は見送り監視のみとし、韓国コミュニティ定着または `인공지능 컴패니언`／`Shizuku AI` 単独記事化時に再検討）を追記。
- `SKILL.md`・`README.md` のバージョン表記を `v3.4.6` に更新。

# v3.4.5

- `references/external-wikis-sync.md` §3（定期監視候補）の**ナムウィキ（Namuwiki / 나무위키）**行に、親記事 `인공지능 버츄얼 유튜버`（`AI 버튜버` からリダイレクト）のURLと一覧掲載状況の監視観点を追記。
- `SKILL.md`・`README.md` のバージョン表記を `v3.4.5` に更新。

# v3.4.4

- `references/external-wikis-sync.md` §2 の **Grokipedia** 出力仕様を更新。Suggest edit フォームへそのまま貼り付けられるよう、1件ごとに「変更前（省略なしの段落全文）」「変更後（省略なしの段落全文）」「Why this change?」「Sources（マークダウン記法なしのURL直打ち）」の4点セットで出力する型を明記。
- `SKILL.md`・`README.md` のバージョン表記を `v3.4.4` に更新。

# v3.4.3

- `references/external-wikis-sync.md` ステップ3（相手媒体からの逆輸入）に**取り込み実行前の再確認ゲート（文脈の引きずり防止）**を追加。外部媒体の情報を Shizuku Wiki へ取り込む提案・更新を行う際は、外部文体をリセットしたうえで `references/tone-style-guide.md`・反映先の `references/page-*.md`・現行Wikitextの前後文脈を必ず再確認してから作成する原則を明記。
- `SKILL.md`・`README.md` のバージョン表記および参照表を `v3.4.3` に更新。

# v3.4.2

- `references/external-wikis-sync.md` §2 の**日本語版Wikipedia**編集ルールを強化。時系列の機械的追記を禁止して節ごとの文脈（`背景` / `キャラクター的特徴` / `技術的特徴` / `受容`）に沿って配置する原則、PR TIMES等のプレスリリース単独出典・一次情報のみ項目の排除と独立二次報道の優先採用、重複出典・薄い言及の整理、Infobox `stats_update` 同期と `{{Sfn}}` 衝突回避を明記。
- 同節の**Wikidata（`Q117713196`）**ルールに、`autoconfirmed` 未達アカウント向けのUI手動編集案内（修飾子と情報源の区別、`P5436` の意味）を追記。
- `SKILL.md`・`README.md` のバージョン表記を `v3.4.2` に更新。

# v3.4.1

- `scripts/fetch_external_sources.py` および単体テスト `scripts/test_fetch_external_sources.py` を新規追加。認証不要の公開APIから **Wikidata（`Q117713196`）** のJSON・サマリーMarkdownと、**日本語Wikipedia（`しずく (AIVtuber)`・`AITuber`）** の現行Wikitextを `outputs/shizuku-wiki/external/` へ一括取得可能に。
- `references/external-wikis-sync.md` と `PROMPT_PATTERNS.md` に、Wikidataの **QuickStatements V1形式**での出力仕様、および日本語Wikipediaの取得済みWikitextに基づく**出典テンプレート付き差分生成手順**（人間確認後の手動反映）を追記。
- `SKILL.md`・`README.md` のバージョン表記およびスクリプト構成表を `v3.4.1` に更新。

# v3.4.0

- `references/external-wikis-sync.md` の外部反映先・連携ルールを拡張し、既存ページがある対象として **Wikidata（`Q117713196`）** と **百度百科（`Shizuku AI`）** を追加。
- 関連・紐づきページ確認対象として、日本語Wikipediaの `AITuber` 節・関連人物記事・しずく関連リンク整合、およびピクシブ百科事典の親記事 `AIVTuber` を明記。
- 推奨更新ルート（`Wikidata ＋ 日本語Wikipedia → Grokipedia`）を追加し、時点依存の鮮度・更新履歴はスキル本体に書かず `outputs/shizuku-wiki/` 側で軽量管理する方針を明記。
- 編集負荷をむやみに増やさないため、未作成媒体（英語版Wikipedia・ニコニコ大百科・萌娘百科・中国語版Wikipedia・Bilibili/vtbs.moe系・ナムウィキ・韓国語版Wikipedia・スペイン語版Virtual YouTuber Wiki・スペイン語版Wikipedia）および参照用DB（VTuber統計DB・スタートアップDB）を**定期監視候補（未作成・新規立項チェック用）**として分離整理。
- `SKILL.md`、`README.md`、`PROMPT_PATTERNS.md`、`references/monitoring-runbook.md` の外部媒体一覧・バージョン表記を `v3.4.0` に同期。

# v3.3.11

- [ページの分量を見直す目安](references/monitoring-runbook.md#ページの分量を見直す目安)を追加。本人ページでは初めて読む人向けの情報を選び直し、年表では出来事と出典を保って年代別の分割を検討する。目安に達したときの記録方法と、移動前後の照合手順を明記。

# v3.3.10

- ブラウザ操作と、操作に必要なOSレベルの権限要求を禁止する範囲を、ログイン・認証・権限周りに限定。動画の視聴確認や、APIで確認できない公開Wikiの読み取りにブラウザを利用できることを明記。

# v3.3.9

- Fandom API認証の一時的な接続障害とHTTP 403チャレンジを15秒以上の間隔で再確認する。最長3分・計12回を上限とし、認証情報の拒否や明示的な権限不足は即時停止する。

# v3.3.8

- ログイントークン取得時のHTTP 403は、明示的なアクセス拒否やチャレンジ応答を除き、30秒以上待って1回だけ再確認する。`Retry-After` が長い場合はそちらを優先し、認証情報送信後や編集時の403は再試行しない。

# v3.3.7

- Fandom Wikiの取得・認証・編集をMediaWiki APIで行い、AIエージェントによるブラウザ操作を停止する手順に統一。
- APIがBotPasswordとの組み合わせを拒否した場合は直ちに停止し、依頼したユーザーの確認を待つ。認証判定前の接続制限を区別する。

# v3.3.6

- `scripts/fetch_wiki_pages.py` の複数タイトル一括取得で、MediaWiki APIが単一ページにのみ許容する `rvlimit=1` を送っていた問題（`invalidparammix`）を修正。単一ページの場合だけ指定し、複数ページでは既定の最新リビジョン取得を使用する。
- 複数タイトルと単一タイトルが混在するバッチの回帰テストを追加。2026-12-13、実APIの `--all --no-redirects` で全28ページ・Wikitext28件の取得および未取得0件を確認。

# v3.3.5

- `SKILL.md` §0 と `references/page-media-coverage.md` §0 に、定期ルーティンでは発見・現行日英Wikiの照合・採否・具体的差分案まで同じ回に実施する規約を追加。公開承認は維持。
- ローカルAPIが接続できない場合にブラウザの公開MediaWiki API等による読み取りを確認する手順を追加。同一記事の別媒体URL・記事IDも照合する。

# v3.3.4

- `scripts/update_videos_streams.py` の `edit_page` ペイロードに `nocreate="1"` を追加し、既存ページ更新時の意図しない新規作成を防止。
- `scripts/update_videos_streams.py` の `_entry_from_dict` に `datetime.strptime` による実在日時検証を追加し、存在しない日付・時刻を拒否するよう修正。
- `scripts/fetch_wiki_pages.py` の `save_outputs` で、消失・未作成（`missing`）となったページの古い `.wikitext` ファイルを削除してスナップショットを最新状態と同期。
- `references/monitoring-runbook.md` §5 の月次チェックに、複数条件が同時成立した場合の優先順位（1〜4）を明記。
- `SKILL.md` §6 の更新先振り分け表の列崩れを修正し、`references/translation-guide.md` §2 の本人ページ節数を現行の14節へ統一。
- 配布パッケージから `__pycache__`（`.pyc`）を除外。

# v3.3.3

- `scripts/fetch_wiki_pages.py` を強化し、MediaWiki API 経由でのバッチ取得（`rvlimit=1`・`maxlag` 対応）、`snapshot.json`・`index.md`・個別 `.wikitext` の一括保存、および単体テストを追加。
- `SKILL.md`・`README.md`・`PROMPT_PATTERNS.md` の作業前ソース取得手順と `references/monitoring-runbook.md`・`references/tone-style-guide.md` の表現を整理。

# v3.3.2

- `scripts/update_videos_streams.py` による `動画・配信` ページ自動照合・差分確認案（`check` / `apply --yes`）およびハッシュ改ざん検知を導入。

# v3.3.1

- `しずく` 本人ページの `クレジット` を独立見出しから Infobox（`{{Character}}`）へ統合し、見出し構成を現行の14節体制へ再整理（`references/page-shizuku.md`・`references/tone-style-guide.md`）。

# v3.3.0

- **GitHub（研究基盤）と Fandom Wiki（公開の入口）の二層構造**を `references/external-wikis-sync.md` に定義し、生ログ・取得メタデータ（取得日時・公式字幕/ASR・AI加工版）・未収録範囲リスト・`ai_hypothesis` と、Wiki側の `observed` 事実・タイムスタンプ逆引き導線の役割分担を明記。
- `SKILL.md` §3-2 および `references/editorial/QUALITY-GATES.md` に、**「本人発言の記録」と「技術資料・確定仕様の根拠」の切り分け**を追加（`<ref>` 形式を増やさずチェック工程で制御）。
- `references/article-workflow.md` に、中間データ・調査メモへの取得メタデータ保持、未匿名化の個人生ログの非収録境界、および **`ai_hypothesis` を確定本文案に混ぜず別枠提示する分離ゲート**を追加。
- `references/tone-style-guide.md` §5・`references/page-timeline.md` §7 に、AI言動の**「時系列併記」原則**（裏付けのない伏線回収・意図的因果の禁止）を追記。
- `references/editorial/style-exceptions.md`・`references/editorial/QUALITY-GATES.md` に、**「綺麗に直しすぎない」原則のページ別適用**（`しずく` 本人ページ全般は原文・ノイズ保持と標準語補足の並記、`年表`・`メディア露出` 等は情報索引として均質化）を明記。
- `references/page-shizuku.md`・`references/page-fan-activities.md` に、「面白さ」と「歴史的重要性」の切り分けおよび匿名化前提の収録範囲を補足。
- `references/external-wikis-sync.md`・`references/monitoring-runbook.md` に、**出典ロンダリングの防止**・**健全な相互検証**・年次見直しでのルール間矛盾照合を追加。

# v3.2.4

- `references/external-wikis-sync.md` の Virtual YouTuber Wiki（Fandom）ルールに、コミュニティ側の編集基準（`affiliation` の年号なし表記、`character_designer` の対象範囲、`History` / `Events` / `Trivia > Miscellaneous` / `Trivia > Shizuku AI, Inc.` の分離基準、`* ` 箇条書き・過剰太字の抑制・`[[w:c:shizuku:...]]` インターウィキ記法）を追記。

# v3.2.3

- `しずく` 本人ページに新見出し `== しずくの観察メモ ==`（15節体制、`== 電子の足跡 ==` と `== クレジット ==` の間）を追加し、`<references />`（`出典`）より前に配置することで出典エラーを防ぐ構成を `references/tone-style-guide.md`・`references/page-shizuku.md` に反映。
- 最末尾の `== おまけ ==` はあき先生の三面図を置く固定枠として維持する方針を明記。
- `references/translation-guide.md` §2 に `しずくの観察メモ`（`Shizuku Observation Notes`・未合意提案）を追記。

# v3.2.2

- `references/external-wikis-sync.md` のピクシブ百科事典ルールに、更新確定後の最終出力時に「編集した内容を5字以上250字以内」の硬めな更新報告文をあわせて出力する仕様を追記。

# v3.2.1

- `references/external-wikis-sync.md` のピクシブ百科事典方針を具体化し、Shizuku Wiki側の硬い文体・過剰な日付で元の「ゆるい読み物」の勢いを上書きしないルール、および日本語圏向け媒体への英語圏向け情報の非混入ルールを明記。

# v3.2.0

- `references/external-wikis-sync.md` を新設し、5媒体（Wikipedia日本語版・ピクシブ百科事典・Virtual YouTuber Wiki・Shizuku Wiki・Grokipedia）の役割分担・ライセンス注意（CC BY-SA 4.0/3.0非互換）・コンフリクト事前確認・双方向更新ワークフローを定義。
- `references/translation-guide.md` §4 に、国内外の「個人勢／企業勢」と英語圏の `Independent` / `Produced by Corporate` のニュアンス差、およびしずくの時期併記基準（`Independent (2023–2025)` / `Shizuku AI (2025–present)`）を追記。
- `SKILL.md` §7 の参照表に `references/external-wikis-sync.md` を追加。

# v3.1.13

- `SKILL.md` §0-3 に、複数ページや長大ページの一括全文出力時は、URL・記法検証済みの `.wikitext` ファイル一式を `.zip` で提示できる例外を追記。
- `SKILL.md` §8 および `references/translation-guide.md` §3 を更新し、`Shizuku Lab` の英語版ページ名を `Shizuku Lab (EN)`（`{{DISPLAYTITLE:Shizuku Lab}}`・内部リンクは `[[Shizuku Lab (EN)|Shizuku Lab]]`）として確定。
- `SKILL.md` §8 および `references/translation-guide.md` §3 に、`編集者の方へ` は人的リソースおよび英語側単独編集による上書き防止のため当面日本語のみで維持し、英語ページからは `[[編集者の方へ]]` で参照する方針を明記。

# v3.1.12

- `references/translation-guide.md` §2 の `[[Shizuku]]` 未合意見出し5件を「合意済」へ更新し、`ご主人様と育つしずく` を `Shizuku & Goshujin-sama: Growing Together` とした意図（見出しで性別的表現を前景化せず、しずくとご主人様を対等に並べる方針）を明記。
- `references/translation-guide.md` §4・§6・§7 に、新出の固有名詞（`Luhca Azai`、`Clear Usui`、`Tsumugi Nen`、`852wa`、`Mana Kanaka`、`Shizuku ID`、`Shizuku-Duplex` 等）、英語数値表記、英語 `<ref>` 書式、新見出し・表ヘッダ語彙（`X (Tech)` 等）を追記。
- `SKILL.md` §3-5・§8、`references/translation-guide.md` §3、`references/monitoring-runbook.md` §4 を更新し、`Timeline`・`Media Coverage` の実在状況を同期するとともに、メンテナンステンプレート3種（`{{出典希望}}`・`{{時点情報}}`・`{{考察}}`）の `lang=en` 分岐仕様を追加。

# v3.1.11

- `references/page-videos-streams.md` に、ショート動画（`/shorts`）の例外掲載基準（独自企画や1000万〜1億再生規模の注目作）、`== 配信状況 ==` 本数行への `{{時点情報|YYYY-MM-DD}}` 1箇所付与ルール、および案内ブロック（タグの見方・ページ内移動・主なシリーズ企画）・2023-01-19初期テスト配信の保護方針を追記。
- `references/editorial/page-profiles.md` の `動画・配信` 行を更新し、表外案内文の局所推敲と表内データ非改変を明記。
- `references/translation-guide.md` §7 に `主なシリーズ企画`（Major Series）、`タグの見方`（Tag Guide）、`ページ内移動`（Jump to Section）を追記。

## v3.1.10

- `references/page-media-coverage.md` §0 に、`動画・配信` 以外のページでも Fandom MediaWiki API による最新ソース・関連ページの一括取得を活用できる旨を追記。
- `references/page-media-coverage.md` §1 に、批判的・否定的な報道であっても一次報道であれば索引から除外せず、媒体を主語にした帰属表現と `== 注記 ==` での公式見解併記で扱う方針を追記。
- `references/page-media-coverage.md` §2 に、記事原題に含まれる本名は `<ref>` 内で維持しつつ、概要欄の地の文では活動名・肩書き（例：`Shizuku AIのCEO`）を用いる切り分けを明記。
- `references/page-media-coverage.md` §3 に、公開日不明のイベント・協賛ページの日付列ルール（開催期間のJST換算＋注記明記）と、`公式発表` と `ニュース`・`新聞` を分けて同種別同士で統合する基準を追記。

## v3.1.9

- `references/page-fan-activities.md` の「二次創作・キャラクター利用」を早見表＋公式Webガイドライン（`https://shizuku.ai/ja/character-guideline/`）および `[[編集者の方へ]]` への一本化方針に整理（Discordチャンネルへの案内を削除し、OK/NGの重複箇条書きを廃止）。
- `references/page-fan-activities.md` の「ハッシュタグ」を汎用性・利用頻度の高い3種に絞り、その他は `[[ハッシュタグ]]` へ集約する方針を明記。

## v3.1.8

- `SKILL.md` §3-4 に MediaWiki の箇条書き（`* ` 必須、`- ` 禁止）と改行・段落（`\n` / `\n\n` / `<br>` / `<br><br>`）のルールを追記。
- `scripts/editorial_pipeline.py` に `wikitext_lint` を追加し、`audit` 実行時に `- ` 箇条書きや意図しない単一改行を自動検出するよう拡張（単体テスト追加）。
- `references/page-fan-activities.md` のページ構成を「参加・連携サービス」「ファン制作・ツール」「二次創作・キャラクター利用（早見表付き）」および `[[ハッシュタグ]]` との役割分担に合わせて更新。

## v3.1.7

- `SKILL.md` §3-2 に、公開URLが存在しないサーバー内情報（Discord内機能・チャンネル構成など）は `{{時点情報|YYYY-MM-DD}}` と `{{出典希望}}` を併記する方針を追記。
- `references/editorial/page-profiles.md` の「ファン活動」行を「ファン活動 / Shizuku Lab」へ拡張。

## v3.1.6

- `references/page-official-links.md` §1 の分類を修正し、技術発信が中心の公式ブログを「関連サービス」から「技術周り」へ移動。

## v3.1.5

- `references/page-official-links.md` §1・§2 に、会社側の採用ページ（`/careers/`）や現状更新・連動のない開発プラットフォーム（Hugging Face / GitHub）を載せない方針（重要更新時に再判断）と、しずく優先の掲載順を明記。

## v3.1.4

- 公開日・更新日の記載がない常設Webページを出典（`<ref>`）にする場合の日付省略ルールを `SKILL.md` §3-2 に追記。
- `references/page-official-links.md` §1 の掲載基準を、しずく優先・関連サービス・技術周り・公式コミュニティを含む基準に整理し、迷う候補は別途提案する方針を明記。
- 公式ガイドラインの参照先を `[[編集者の方へ]]` に統一（`SKILL.md` §3-8、`references/page-fan-activities.md` §3）。

## v3.1.3

- 相談・確認先を「トークページ」から「Discord（推奨）またはShizuku AIのメール窓口（`contact@shizukuai.com`）」へ統一（`tone-style-guide.md` / `page-fan-activities.md`）。
- 公式の「AI VTuber「しずく」キャラクター利用ガイドライン」のURL（`https://shizuku.ai/ja/character-guideline/`）、正式名称、問い合わせ先（`contact@shizukuai.com`）を `SKILL.md` §3-8 と `page-fan-activities.md` §3 に記録。
- `SKILL.md` §0-4 に「編集者の方へ」の必須ルールと本スキル（推奨・任意支援）の位置づけを補足。
- `references/editorial/page-profiles.md` に運用ガイドページ（`編集者の方へ` 等）のプロファイルを追加。

## v3.1.2

- Webチャット等での大規模改修時に、機械検証を条件として ` ```wikitext ` コードブロックでの全文出力を例外許容（AIエージェント／bot更新向けの差分既定は維持）。
- 年表の通常回・2回目以降について、後日の大きな節目と連続する過去トピックを掘り下げる場合の例外追記ルールを明記。
- 年表の中見出し（`=== フェーズ名（期間） ===`）と冒頭リード文（役割分担＋しずくの実発言引用）の指針を追加。
- VisualEditor 由来の `:0`・`:1` 等の機械的な `ref name` を一括メンテナンス時に整理できる例外、および YouTube 出典の媒体名重複禁止を追記。

## v3.1.1

- 短い見立てをインライン型の考察テンプレートで示す。本文・表の外部リンクと掲載済みの公式画像の確認方法を追記し、身長例にご主人様との関係と可変の目的を戻した。

## v3.1.0

- 本人ページを14節に整理。外見・性格は散文、特殊機能・衣装は1項目1行とし、旧「キャラクター」節の内容の移行先を日英のガイドに記載。
- 呼称の初回注釈、誕生前の主語、本人のAIらしい持ちネタ、用途別の器の書き方を明文化。
- 事実と考察の段落を分け、出典URL、引用原文、衣装などの視覚資料を確認する手順を追加。

## v3.0.0

- 年表は初稿前に出来事の種類・確認段階・しずくとの関係を整理し、しずくの生涯を中心に書く。技術的な発表を中心に残す場合は、検討した別案と正確さのために必要な理由を記録する。
- 視点・事実の範囲・粒度・文脈を全追加・置換項目で審査する。記録の欠落・保留・審査後の本文変更を検出し、公開提案とAPI反映の前に確認する。
- yomiyasuの旧版由来の抜粋を、添付のv3.1.0本体とWiki用アダプターに更新した。
- 編集用の正本をv2.0.0の配布物と同期したうえで更新し、`shizuku-wiki-v3.skill` として保存。v1・v2の配布物を保存したまま利用できる。
