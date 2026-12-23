# Daraidaの追加辞書

Android向け日本語キーボード「Daraida」に追加できる辞書。

| ファイル | 内容 |
| --- | --- |
| `daraida-anime.txt.gz` | アニメ・漫画・ラノベ・ゲームの作品名、キャラクター・声優・漫画家・VTuberの名前。作品の略語からは正式名称も出る |
| `daraida-general.txt.gz` | 人名・地名などの固有名詞と新語 |
| `daraida-abbreviations.txt.gz` | 「あけおめ」「なるはや」などの日常の略語と、その正式な言い方 |

## 使い方

1. [最新のリリース](https://github.com/minittupoyo/daraida-dictionaries/releases/latest)からファイルをダウンロードする
2. Daraidaの設定で「追加辞書」→「ファイルから追加」を開き、ファイルを選ぶ

新しい版を読み込むと、同じ名前の辞書が置き換わる。

## 形式

UTF-8のテキストをgzipで圧縮したもの。`#`で始まる行は辞書の情報で、残りは「よみ・単語・コスト」のタブ区切り。コストは小さいほど優先される。

## 更新

毎月15日に、GitHub Actionsが元データを取得し直して新しい版を公開する。語数の推移は[HISTORY.md](HISTORY.md)に記録する。

手元で作る場合は、前回のリリースのファイルを`previous/`に置いて`python3 build.py previous`を実行する。結果は`release/`に出る。

略語の辞書は`data/abbreviations.txt`から作る。作品名の略語はWikidataの別名から選び、読みは正式名称の読みから推定する。

`data/counts.tsv.gz`は、[CC-100日本語](https://huggingface.co/datasets/range3/cc100-ja)と日本語版Wikipediaに各語が現れた回数。更新しないため、新しく「固有名詞・新語」に入るのはこの表にある語に限られる。

## 出典とライセンス

次のデータから語を選別し、コストを付け直した。辞書全体を[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/deed.ja)で配布する。

- [mozcdic-ut-jawiki](https://github.com/utuhiro78/mozcdic-ut-jawiki): CC BY-SA。[日本語版Wikipedia](https://ja.wikipedia.org/)に基づく
- [mozcdic-ut-sudachidict](https://github.com/utuhiro78/mozcdic-ut-sudachidict): [Apache License 2.0](LICENSES/Apache-2.0.txt)。[SudachiDict](https://github.com/WorksApplications/SudachiDict)に基づく([著作権表示](LICENSES/SudachiDict-LEGAL.txt))
- [mozcdic-ut-personal-names](https://github.com/utuhiro78/mozcdic-ut-personal-names): [Apache License 2.0](LICENSES/Apache-2.0.txt)
- [mozcdic-ut-place-names](https://github.com/utuhiro78/mozcdic-ut-place-names): Public Domain。日本郵便の郵便番号データに基づく
- [Wikidata](https://www.wikidata.org/): CC0。語の選別と、作品名の略語に使用
