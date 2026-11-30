# ResponseBoard

LLM の作業結果を、長い最終応答を読まずに一目で分かるようにするボード。
Claude 以外の LLM でも、LLM を使わない作業（人やスクリプト）でも同じ形で記録する。

## つくり

```
LLM / 人 / スクリプト ─→ .responseboard/status.json ─→ rb（形のチェック・記録） ─→ runs.db（SQLite）
                                                                    └→ ボード
```

| 場所 | 中身 |
|---|---|
| `src/responseboard/` | 本体（標準ライブラリだけ）。`status.py` 形のチェック、`store.py` SQLite、`gitsnap.py` git の差分、`ignore.py` 外す一覧、`cli.py` rb コマンド |
| `scripts/rb.cmd` | rb コマンドの起動役 |
| `hooks/rb_hook.py` | Claude Code と Codex のつなぎ役（SessionStart / UserPromptSubmit / Stop フック。Codex は `--tool codex`）。中身は本体を呼ぶだけ |
| `hooks/install_claude.py` / `install_codex.py` | Claude Code / Codex に入れる・外す（全体か個別か） |
| `hooks/claude_rules.py` | LLM に渡す決まりの文（CLAUDE.md・AGENTS.md の節と SessionStart で同じ文。道具の名前だけ変わる） |
| `hooks/claude_transcript.py` / `codex_transcript.py` | 記録ファイルから今回の会話を読む |
| `schema/status.schema.json` | 1 回の実行結果の形（`responseboard/status@1`） |
| `samples/status.sample.json` | 見本のデータ |
| `board/responseboard.html` | ボード（見本データを中に埋め込んである） |
| `scripts/make_sample.py` | 見本データを作る（一時的な git リポジトリで 7 回分を本当に記録する） |

## rb コマンド

```powershell
<取得したフォルダ>\scripts\rb.cmd done "ビルド成功" --summary "テスト 12 件通過"
rb fail "デプロイ失敗"
rb ask "公開の確認" --ask "公開しますか？|*はい|いいえ"    # * はおすすめの選択肢
rb running "変換中"                                        # 実行中。終わるまで記録しない
rb record [--talk 会話.json]                               # LLM が書いた status.json を記録する
rb check                                                   # 形だけ確かめる
rb extract [最終応答.md] [--tool 道具]                       # 最終応答からローカル LLM で下書きを作って記録する（下）
rb history                      # このフォルダの履歴
rb history --all --status failed --limit 50                # 全プロジェクトの失敗
rb history --json
rb left [--all] [--json]                                   # 置き去り（行き先の無い「残したこと」）
rb import-jsonl <古い history.jsonl>
rb serve [--open]                                          # 手元のボード http://127.0.0.1:28000/
rb statusline [--no-color]                                 # ステータスライン用の 1 行
rb ignore [--remove | --list]                              # 外す一覧にこのフォルダを足す・外す
```

どれも今いるフォルダ（`--dir` で変えられる）の `.responseboard/status.json` を扱う。
`done` / `fail` / `ask` は、前の `status.json` の `section` と `tasks`（カンバン）を引き継ぐ。

### 最終応答から抜き出す（rb extract）

`status.json` を書かない LLM や道具のために、最終応答の文（ファイルか標準入力）をローカル LLM に読ませて、
その回の下書き（状態・題・要約・質問・確認・残したこと・次にやること）を作り、記録する。

```powershell
Get-Content answer.md -Raw | rb extract --tool aider       # 記録まで
rb extract answer.md --no-record                           # status.json を書くだけ
```

- LLM は OpenAI 互換の口（`/chat/completions`）で呼ぶ。Ollama・llama.cpp の llama-server・LM Studio のどれでもよい。
  場所は `RESPONSEBOARD_LLM_URL`（既定 `http://127.0.0.1:11434/v1` = Ollama）、モデルは `RESPONSEBOARD_LLM_MODEL`（既定 `gemma4:e2b`）
- `source.written_by` は `extractor`。最終応答そのものはその回の「会話」に残すので、ボードで下書きと見比べられる
- モデルの出力は字数・選択肢の数を整えてから書くので、`rb check` を必ず通る。質問があれば `needs_you` にする
- 題と要約に、元の文に無い数字があれば警告し、説明に書く（小さいモデルは数字を落としたり変えたりする）
- 2026-10-21 の試し（RTX 3050 6GB、Ollama）: gemma4:e2b は 1 回目が読み込み込みで約 70 秒、続けてなら約 17 秒。
  qwen3:4b-instruct は速い（約 10 秒）が、「117 何件」のように余計な漢字が混ざり、「まだコミットしていない」を残したことに入れなかった。
  速くしたいなら、gemma4:e2b を llama.cpp（SSD から読み込み約 3.5 秒）で動かして `RESPONSEBOARD_LLM_URL` をそちらに向ける

### 書き忘れを自動で補う

Claude Code・Codex の Stop フックは、その回に `status.json` が書かれていないとき、最後の返事から `rb extract` で下書きを作れる。
動き方は `%USERPROFILE%\.responseboard\config.json`（履歴のデータベースの隣）の `extract` で選ぶ。
フックには利用者の環境変数が届かないことがあるので、設定はファイルに置く（`RESPONSEBOARD_EXTRACT` などの環境変数があればそちらが勝つ）。

```json
{"extract": "after_block", "llm_url": "http://127.0.0.1:11434/v1", "llm_model": "gemma4:e2b"}
```

| `extract` | 書かれていないとき |
|---|---|
| `after_block`（既定） | 一度止めて LLM に書かせる。それでも書かれなければ、最後の返事から下書きを作る |
| `instead` | 止めずに、すぐ最後の返事から下書きを作る |
| `off` | 一度止めて書かせるだけ（前の動き） |

- 抜き出しは数十秒かかり、フックの待ち時間（10 秒）より長いので、裏で動かす。フックはすぐ返り、結果は少しあとにボードに出る。
  様子は `.responseboard/extract.log`
- 「最後の返事」は、Codex なら `last_assistant_message`、Claude Code なら記録ファイルの最後の道具の後の AI の発言。会話は今回の分を全部残す
- 抜き出しの間に次の回が始まって `status.json` が書かれたら、それを上書きしない（下書きは捨てる）
- 書いたが形が違う `status.json` は、抜き出しで上書きしない（一度止めて直させ、それでも駄目なら警告だけ）
- ローカル LLM が動いていなければ、`extract.log` にそう書いて何もしない

## 入れる（Claude Code）

```
git clone https://github.com/lancard-aikawa/ResponseBoard.git
```

リポジトリを取得し、取得したフォルダは動かさない（フックはこのフォルダを絶対パスで呼ぶ）。要るのは PATH の通った
Python 3.11 以上だけ。あとは Claude Code に次のように頼めば、Claude が入れ方を聞いてから実行する。

> `<取得したフォルダ>/README.md` の「入れる」を読んで ResponseBoard を入れて。全体か個別かは私に聞いて。

入れ方は 2 つ。どちらも何度実行しても同じ結果になる（済んでいる所は飛ばす）。

| 入れ方 | コマンド | 動く所 |
|---|---|---|
| 全体 | `python <取得したフォルダ>/hooks/install_claude.py --scope user` | どのフォルダでも。外す一覧（下）に書いたフォルダだけ動かない |
| 個別 | `python <取得したフォルダ>/hooks/install_claude.py --scope project <フォルダ> [--name 表示名]` | そのプロジェクトだけ |

外すときは同じコマンドに `--uninstall` を付ける。履歴のデータベースと各フォルダの `.responseboard/` は残る。

**全体**（`~/.claude/settings.json`。`CLAUDE_CONFIG_DIR` があればその中）:

1. SessionStart / UserPromptSubmit / Stop フックと statusLine を、今の設定に混ぜて足す（別の statusLine があれば残す）
2. 決まり（status.json の書き方）は、セッションの始めに SessionStart フックが Claude に渡す。各フォルダの CLAUDE.md は書き換えない
3. 外す一覧 `%USERPROFILE%\.responseboard\ignore` を作る
4. 初めて動いたフォルダに `.responseboard/` を作り、その中に `*` だけの `.gitignore` を置く（プロジェクトの `.gitignore` は触らない）
5. 個別に入れたプロジェクト（`.claude/settings*.json` に rb_hook.py がある）では、全体のフックは何もしない。二重には動かない

**個別**（そのプロジェクトの `.claude/settings.local.json`。この PC 用なので local）:

1. UserPromptSubmit / Stop フックと statusLine を足す（別の statusLine があれば残す）
2. `CLAUDE.md` に `<!-- responseboard:start -->` 〜 `end` の節を足す（無ければ作る）
3. `.gitignore` があれば `.responseboard/` を足す
4. 最初の 1 件を記録して、ボードのプロジェクト一覧に出す

## 入れる（Codex）

Codex（0.162 以降。アプリ・VS Code 拡張・CLI のどれでも）のフックは Claude Code と同じ形なので、同じ `rb_hook.py` を
`--tool codex` で呼ぶ。Codex の `notify` は使わない（1 つしか持てず、アプリの computer-use が使っている）。

| 入れ方 | コマンド | 書く所 |
|---|---|---|
| 全体 | `python <取得したフォルダ>/hooks/install_codex.py --scope user` | `~/.codex/hooks.json`（`CODEX_HOME` があればその中）。SessionStart / UserPromptSubmit / Stop |
| 個別 | `python <取得したフォルダ>/hooks/install_codex.py --scope project <フォルダ> [--name 表示名]` | `<フォルダ>/.codex/hooks.json`（UserPromptSubmit / Stop）と `AGENTS.md` の節 |

- **入れたあと、Codex で `/hooks` を開いて ResponseBoard のフックを信頼（trust）する。**Codex は信頼していないフックを飛ばす。
  個別のときは、プロジェクト自体も信頼されている必要がある。フックの中身（ResponseBoard の場所）が変わると、信頼し直しになる
- 決まりは `AGENTS.md` の節か、SessionStart フックで渡す（`source.tool` は `codex`）。Codex にはステータスラインを足す口が無いので、結果はボードで見る
- 会話は Codex の記録ファイル（`transcript_path`）から読む（`hooks/codex_transcript.py`）。ユーザーの発言の頭に VS Code 拡張が付ける
  「# Context from my IDE setup」と `<environment_context>` は省く。道具は 1 行（code mode の `exec` は中の `exec_command` のコマンド）、
  パッチは触ったファイルの場所だけ。Codex はこの形を「安定していない」としているので、読めないときは頼み（UserPromptSubmit の `prompt`）と
  最後の返事（Stop の `last_assistant_message`）の 2 つだけを残す
- 2026-10-21 に Codex 0.162 の `codex exec` で 1 回通して確かめた（フックは `-c` で渡し、`--dangerously-bypass-hook-trust` で 1 回だけ信頼を飛ばした）

### 外す一覧（ignore）

`%USERPROFILE%\.responseboard\ignore`（履歴のデータベースと同じフォルダ）に、ResponseBoard を動かさないフォルダを
1 行に 1 つ書く。そのフォルダの下も全部外れる。全体・個別のどちらで入れたフックにも効き、ステータスラインも出なくなる。

```text
# コメント
C:/Users/me/Downloads
~/scratch/*          # * と ? が使える。~ はホームフォルダ。Windows では大文字と小文字を区別しない
```

```powershell
rb ignore            # 今のフォルダを足す
rb ignore --remove   # 外す（* で外れているときは、その行を書き直すよう言う）
rb ignore --list
```

## 履歴のデータベース

- 置き場所: `%USERPROFILE%\.responseboard\runs.db`（全プロジェクト共通）。`RESPONSEBOARD_DB` で変えられる
- 表 `runs` に 1 回 1 行。`status.json` の中身は丸ごと `raw_json` に入れ、検索に使う項目（日時・プロジェクト・
  道具・状態・題・要回答の数・失敗した確認の数）だけを別の列にする。形が変わっても古い行を読める
- 同じ内容をもう一度記録しても行は増えない（`run_key` は内容のハッシュ）
- WAL モードと 5 秒の待ち時間で、複数のセッションが同時に書いても壊れない
- `status.json` の `history` は、記録のたびにこの表から同じプロジェクトの直近 10 件で埋める
- 各行に `section_id`（セクションの id）を持つ。履歴はセクションごとにまとめて見る
- 古い形のデータベースは、開いたときに今の形（user_version 3）へ作り直す（同時に開いても 1 回だけ）

## 会話

各回の会話を表 `run_talk` に残し、ボードの「過去」の「💬 会話」で読む（ふだんは畳んである）。

- 残すのは、ユーザーが書いたこと・AI が書いたこと・道具を使った 1 行（`Bash: テストを動かす` など）・編集したファイルの場所
- Claude Code が自分で入れる発言（裏の作業が終わった知らせ・コマンドの出力）は「🔔 知らせ（あなたの発言ではない）」として枠の無い 1 行で出す。
  VS Code が添える開いたファイル・選んだ範囲は省き、スラッシュコマンドは `/名前 引数` にする。
  前に保存した会話は `python hooks/claude_backfill.py --retag --apply` で同じように分け直せる
- 残さないのは、考えている途中の文・道具の出力・**編集の中身**（「± 差分」の方が正確なので）・system-reminder・サブエージェント
- 「過去」の「💬 会話を読む」で、幅の広いダイアログに開く（スマホでは画面いっぱい）。「◀ 前の回」「次の回 ▶」で
  会話のある回をたどると、後ろのボードも同じ回に移る。Esc で閉じる
- 続けて使った道具と編集は「⚙ 操作 5 ・ ✎ 編集 2」の 1 行に畳む
- AI の返事は Markdown として描く（見出し・箇条書きの入れ子・表・コード・引用・リンク）。HTML は使わず DOM で組み立てるので、
  返事の中の `<script>` などはそのまま文字で出る。リンクは http(s) だけ
- Claude Code では Stop フックが記録ファイル（`transcript_path`）から今回の分を読む（`hooks/claude_transcript.py`）。
  ほかの LLM や手作業は `rb record --talk <JSON>`（`[{"role": "user", "text": "…"}, …]`。形は `src/responseboard/talk.py`）
- 1 件 2 万字、1 回 20 万字で切る。会話はこの PC の runs.db の中だけに置く
- 会話のダイアログの上の欄で、その回の会話の中を探せる。当たった発言だけを残して、当たった所に印を付ける
- 会話を残し始める前の回（や `rb done` で記録した回）には、あとから入れられる（Claude Code だけ）:
  `python hooks/claude_backfill.py`（入れる回と件数を出すだけ）→ `python hooks/claude_backfill.py --apply`（入れる）。
  その回の前の回が記録された時刻から、その回が記録された時刻までの発言をその回のものとする（`recorded_at` は rb の時計なので確か）。
  プロジェクトの最初の回は、最後にユーザーが書いた所から後だけ。もう会話のある回には触らない

## やり残し（残したことの行き先）

`run.not_done`（ボードでは「残したこと」）の各項目に行き先を付ける。「しなかった」とまとめると、続きに回すものまで「もうやらない」と決まったように見えるので、行き先で分けて出す。次の回に必ず続きが来るとは限らないので、「次にやる事」だけに頼らない。

| 行き先 | 書き方 | 意味 |
|---|---|---|
| タスク | `"task": "t13"` | 続きをやる。`tasks` に未着手のタスクを置いて、その id を書く |
| やらないと決めた（見送り） | `"drop": true` | やらないと決めた（ユーザーが「やらない」と言ったものも）。理由は `reason` に |
| 置き去り | どちらも無い | 行き先が決まっていない。ボードで ⚠ と目立たせる |

- 一部だけやったときは、タスクを分けて、やった方を完了、残りを未着手に置く。`run.next` はそのタスクを指すだけにする
- 置き去りは、後の回で**同じ題のまま** `not_done` に書き直して `task` か `drop` を付けると拾える（後の言葉が勝つ）
- rb は記録のたびに `status.json` の `left_behind` に置き去りを埋める（新しい 20 件）。次の回の LLM にも見える。`rb left` でも見られる
- セクションの「したこと・残したこと」は別に持たない。そのセクションの回の記録を集めて、現在のカードの「🧾 この範囲の記録」に出す
  （置き去り・タスクにした・見送り・した回。選んだ回の時点まで）。プロジェクト全体の一覧は「🧾 残したこと」のダイアログ
- **次にやる事の取りこぼし**: 前の回の `run.next` を、次の回が取り上げず（`run.from_next: true`、題に含む、`next.task` のタスクが動く、
  のどれも無い）、`not_done` にも書かなければ、自動で置き去りにする（理由「前の回の「次にやる事」。この回では扱われなかった」）

## rb が決めること

LLM に書かせると狂うものは、rb が記録のときに決める（2026-10-20 の評価で見つかった）。

| 項目 | 決め方 | 理由 |
|---|---|---|
| `run.finished_at` | 書かなくてよい。Claude のフックでは、そのターンの外の時刻は記録した時刻に置き換える | LLM は今の時刻を知らず、推測の時刻が最大 5 時間ずれた |
| `run.id` | 書かなくてよい。Claude のフックでは 1 ターンに 1 つの id を rb が持ち、LLM の id は使わない | 前の回の id を写すと別の回が上書きされる。同じターンで直したときは同じ回として置き換える |
| `run.changes` | git があれば git の差分を正としてボードに出す | LLM の一覧は git のある 16 回中 5 回で書き漏れた |

## git の差分

プロジェクトが git の中にあれば、rb は記録のたびに作業中のファイルの写し（git の tree）を取り、
**前の実行の写しとの差分**を表 `run_git` に残す。コミットしていない変更も、新しいファイルも、その 1 回で変わった分だけが出る。

- 写しは別の index ファイルで作る。ユーザーの index・ブランチ・ref は変えない（`.git/objects` に物が増えるだけで、git add と同じ）
- 差分の文字は記録のときに保存するので、あとで git gc が写しを消しても見られる。長い差分は 50 万字で切る
- 前の写しが無いときは最後のコミットから、コミットも無いときは最初からの差分になる。間のコミットは一覧にする
- `.responseboard/` は含めない。git の呼び出しは全部で 6 秒まで。git が無い・遅いときは差分なしで記録する

## 手元のボード（rb serve）

`rb serve` で `http://127.0.0.1:28000/` にボードを出す（ポート 28000 は LPortMan に登録済み）。
127.0.0.1 だけで受け付け、読むのは履歴のデータベースに載っているプロジェクトの `status.json` だけ。

- 右上の選択でプロジェクトを切り替える（全プロジェクト共通の runs.db から一覧を作る）
- 3 秒ごとに変化を確かめ、`status.json` か履歴が変わったら描き直す。選びかけの答えと、開いた欄は残す
- 同じ HTML を Artifact や `file://` で開いたときは、見本データ（`samples/board.sample.json`）を出す

| API | 中身 |
|---|---|
| `/api/overview?path=` | 履歴（新しい順）。セクション・各タスクの列・git の行数つき |
| `/api/run?path=&id=` | その回の `status.json`（記録した時のまま）と git の変更 |
| `/api/diff?path=&id=` | その回の差分（文字） |
| `/api/talk?path=&id=` | その回の会話 `{items, truncated}` |

## ステータスライン

`rb statusline` は `status.json` から 1 行を作る（データベースは読まないので速い）。

```
▲ あなたの番 2件 │ 手元のボードを作った │ ■■■□ 3/4 │ +120 −8 │ 5分前
◐ 作業中 3分 │ 前回: ● 完了 │ 前の作業 │ 10分前        ← 質問を送ったあと、status.json が書かれるまで
```

`+120 −8` はその回に git で増えた行と減った行。rb が記録するときに `status.json` の `git` に書き、
その回の `run.id` と合うときだけ出す（前の回から引き継いだ数は出さない）。git でないプロジェクトや、何も変わらなかった回には出ない。

Claude Code では `.claude/settings.json` の `statusLine` から `hooks/rb_statusline.py` を呼ぶ（5 秒ごとに更新）。
他の道具のステータスバーやプロンプトからは `rb statusline` を呼ぶ。

## ボードの形

```
最新の信号（いつも一番新しい実行）
履歴 ── セクションごとの流れ。丸 1 つが 1 回の実行。押すとその時点を見る
  第 1 段 ●─●─▲
  第 2 段 ✕─●─●
  第 3 段 ▲
過去（したこと・残したこと） │ 現在（取り組み範囲・プロジェクト全体） │ 未来（次にやること・質問）
```

- **履歴は別の軸**。丸を選ぶと、過去・現在・未来の 3 枚がその時点の中身に変わる（現在＝その時点の段取りとカンバン、
  未来＝その時点の予定と「実際にこのあとしたこと」）
- **絞り込みは双方向**（クロスフィルター）。セクションを押すと、そのセクションの実行だけが明るく残り、カンバンもそのセクションに絞る。
  カンバンのカードの「履歴で見る」を押すと、そのタスクを動かした実行（列が変わった・次にやることに指した）だけが明るく残る
- 3 枚とも、ふだんは 1 行の要約と札だけ。短い中身（変えたファイル・確認・動いたタスク・残したこと・説明・段取り・手順）は折り畳む。
  開いた欄は描き直しても開いたまま。質問だけは、答えが要るので最新のときは開いて出す。説明は Markdown で描く
- 広さの要るもの（会話・差分・カンバン）は、幅の広いダイアログで開く（スマホでは画面いっぱい）。
  「◀ 前の回」「次の回 ▶」でその中身のある回をたどると、後ろのボードも同じ回に移る。Esc で閉じる
  - 会話と差分は 1 つのダイアログのタブ（💬 会話 ｜ ± 差分）。会話の中の「✎ ファイル → ±」を押すと、差分のそのファイルへ移る
    （プロジェクトの外のファイルと、Bash で書き換えたファイルは出ない。差分にはどちらも入る）
  - 差分は全部で 600 行までならファイルを全部開いて出し、それより長いとファイルごとに畳む（「すべて開く」「すべて畳む」）。
    git で何も変わらなかった回にはボタンを出さない
  - カンバンは 4 列（作業中・確認待ち・未着手・完了）で、その回の時点のタスク。「履歴で見る」を押すとダイアログを閉じて履歴を光らせる。
    タスクのカードには、そこへ回された残したことも出る
  - 「🧾 残したこと」は、プロジェクト全体の残したことを行き先ごとに（その回の時点まで）
  - 「☰ 回の一覧」は、全部の回を題で並べ、題やセクションで絞り込める。押すとその回へ移る（履歴の丸には題が無いので）
- ← → キーで前後の回へ移る（ダイアログを開いているときはダイアログの回）。入力欄の中では効かない
- 選んだ回は URL（`#run=…`、ライブ表示ではプロジェクトの `p=…` も）に残るので、読み込み直しても、リンクを開いても同じ回が出る
- 「過去」の「⧉ Markdown でコピー」で、その回の要約（状態・変えたファイル・確認・残したこと・次にやること・質問）を Markdown で写せる
- 履歴の下の「⇅ セクションの行き来」（ふだんは畳む）は、セクションを 1 行ずつに並べ、回を時間順に置いた図。
  新しいセクションへ移ると下の行へ分かれ、前のセクションに戻ると、その行へ点線で合流する（上の履歴は時間順に並べるだけなので、戻ったことが分からない）
- 履歴の上に、丸の見方（● 完了・▲ あなたの番・✕ 失敗・◐ 実行中）とそれぞれの数を出す。失敗が 0 なら 0 と出る
- 過去の回を見ているあいだ、「の時点を見ています ／ 最新に戻る」の帯は画面の上に貼り付いて、下へずらしても消えない
- 新しい回が実行中のときは、その前の回の質問も未来の欄に出す（答えを送って始まった回かもしれないので、「答えていない」とは書かない）
- 会話の「あなた」の発言が「答えをコピー」で作った文（どの行も「質問？ → 答え」）なら、「▲ 質問への答え（ボードから）」と添える

### ボタンの形

押せるものは 5 種類。形で見分けられるようにする（色だけに頼らない）。

| 種類 | 形 | 例 |
|---|---|---|
| 開閉 | 枠つき、先頭に ▸ / ▾ | したこと、残したこと、説明、段取り |
| ダイアログを開く | 枠つき、末尾に ⤢、件数は灰色の丸札 | 💬 会話を読む ⑥ ⤢、± 差分を見る、▦ カンバン |
| 絞り込み（入／切） | 角の丸い枠。入っている間は塗る | 履歴をこの範囲で絞る、履歴で見る、セクション: … ✕ |
| 移動 | ◀ か ▶ が付く | ◀ 前の回、次の回 ▶、そこへ ▶、最新に戻る ⏭ |
| 実行 | 塗り（主役）は 2 つだけ | 答えをコピー、最新に戻る |

### 絵文字と記号の使い方

1 つの記号に 1 つの意味だけを持たせ、必ず言葉と並べる。

| 記号 | 意味 | 使う所 |
|---|---|---|
| ● ▲ ✕ ◐ | 完了・あなたの番・失敗・実行中 | 信号、履歴の丸、札。形が違うので色が見分けにくくても読める |
| 🕘 📍 🧭 | 過去・現在・未来 | 3 枚の見出し。大きな区切りだけに使い、目印にする |
| ✅ ↪ ± 📝 ⇄ 💬 ▦ | したこと・残したこと・差分・説明・動いたタスク・会話・カンバン | 折り畳みとダイアログの見出し |
| ⤢ | ダイアログで開く | ボタンの末尾 |
| → ▦ ⊘ ⚠ 🧾 | 続きはタスクへ・やらないと決めた・置き去り・この範囲の記録 | 残したことの行き先。⊘ は「やらないと決めた」だけに使う。置き去りだけ橙で太く |
| ⚙ ✎ | 道具を使った・ファイルを編集した | 会話の中の畳んだ 1 行。点線の枠で押せると分かる |
| ● ◐ ○ ✕ | 段取りの 完了・作業中・未着手・止まっている | 段取りの欄 |
| +12 −3 | 足した行・消した行（緑・赤） | 差分 |

飾りの絵文字は置かない。押せるものは枠か塗りのある形（丸・枠つきの見出し・ボタン）にし、押せない札は枠なしの平らな形にする。

`run.next`（2026-10-19）: 再開したときに会話を読み返さずに始められるように、次に取りかかることを書く。
`title`（40 字）・`detail`（400 字。何をするか・なぜ次か・終わりの条件）・`steps`（最初の手順、80 字 × 8 つまで）・`task`（tasks の id）。
`tasks[].detail`（400 字）は、項目ごとの「何をするか・終わりの条件」。カンバンと一緒に次の実行へ引き継ぐ。
⛔ 前は次の項目の中身を書く欄が無く（題名 40 字だけ）、長い説明を `run.notes` に入れても毎回上書きされて「くわしく」に畳まれ、再開時に判断しにくかった

`run.asks` には、ユーザーの判断が要ることだけを入れる。長い説明は `run.notes` に入れ、ボードでは「くわしく」に寄せる。
`source.written_by` に、LLM が自分で書いたか（`llm`）、フックか（`hook`）、最終応答から抜き出したか（`extractor`）、
rb で手で書いたか（`manual`）を残す。

## 確かめ方

- 本体・フック・配信: `python -m unittest tests.test_hook tests.test_rb tests.test_server tests.test_statusline tests.test_install tests.test_git tests.test_scope tests.test_talk -v`
- ボード: `npm install` のあと `npm test`（jsdom で見本を描き、時点の切り替え・差分・絞り込み・答えのコピーと、
  `[object ...]`・`false`・`undefined` の文字が出ないことを見る）。
  DOM の `append()` に配列を渡すと `[object HTMLDivElement]` という文字になるので、配列は `...` で展開して渡す
- 見本とスキーマ: `uv run --no-project --with jsonschema python -c "..."`（Draft 2020-12）

## ライセンス

MIT（[LICENSE](LICENSE)）
