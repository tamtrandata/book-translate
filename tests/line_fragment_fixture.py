"""Real readings of lines 1 to 3 and 11 to 12 of page 7 of the sample book (a Chinese PDF read by BabelDOC), as the
reader stores them. The page is a list of quotations, each printed as one line of 12 pt PMingLiU.

The layout model cut line 2 and line 12 into several boxes, and the reader could not match three of them to glyphs
(`glyph_text` None): the centre of the last glyph of 在「快樂」 lies on the edge of its box, and the boxes of 智 and
慧, lie a few points above or below the glyphs they hold."""

from booktrans.paragraphs import Piece


def pieces(rows):
    return [Piece(page=r["page"], box=r["box"], order=r["order"], occurrence=r["index"], glyph_text=r["glyph_text"],
                  page_height=r["page_height"], start_anchor=r["start_anchor"], end_anchor=r["end_anchor"])
            for r in rows]


ROWS = [
    {'index': 12, 'page': 7, 'text': '子 , 舊 了 沒 關 係 ,撕破就不好。', 'order': 7152, 'box': (153.9, 354.3, 330.1, 371.0), 'page_height': 842.0, 'glyph_text': '子,舊了沒關係,撕破就不好。', 'start_anchor': (7, 0, 8), 'end_anchor': (7, 0, 21)},
    {'index': 13, 'page': 7, 'text': '2. 「 年 輕 」和「 努 力」, 總是', 'order': 7167, 'box': (71.2, 372.3, 242.5, 386.5), 'page_height': 842.0, 'glyph_text': '2. 「年輕」和「努力」,總是', 'start_anchor': (7, 1, 0), 'end_anchor': (7, 1, 14)},
    {'index': 14, 'page': 7, 'text': '站', 'order': 7182, 'box': (244.9, 375.2, 257.7, 389.4), 'page_height': 842.0, 'glyph_text': '站', 'start_anchor': (7, 1, 15), 'end_anchor': (7, 1, 15)},
    {'index': 15, 'page': 7, 'text': '在 「 快 樂 」', 'order': 7183, 'box': (257.9, 372.3, 315.9, 386.5), 'page_height': 842.0, 'glyph_text': None, 'start_anchor': None, 'end_anchor': None},
    {'index': 16, 'page': 7, 'text': '這', 'order': 7188, 'box': (322.4, 374.7, 334.7, 390.7), 'page_height': 842.0, 'glyph_text': '這', 'start_anchor': (7, 1, 21), 'end_anchor': (7, 1, 21)},
    {'index': 17, 'page': 7, 'text': '一 邊 的 。', 'order': 7189, 'box': (336.0, 372.3, 382.1, 386.7), 'page_height': 842.0, 'glyph_text': '一邊的。', 'start_anchor': (7, 1, 22), 'end_anchor': (7, 1, 25)},
    {'index': 18, 'page': 7, 'text': '3. 記得 有 人說過,走 人 生的 旅程就 像 爬山一 樣,看起 來 是 走 了 許 多 冤 枉 的 路,但 終於到了山頂。', 'order': 7194, 'box': (71.4, 391.4, 524.5, 422.7), 'page_height': 842.0, 'glyph_text': '3. 記得有人說過,走人生的旅程就像爬山一樣,看起來是走了許多冤枉的路,但終於到了山頂。 ', 'start_anchor': (7, 2, 0), 'end_anchor': (7, 3, 7)},
    {'index': 34, 'page': 7, 'text': '11. 有 人 得 意 , 看 背 影 就 可 以 知 道 ; 有 人 失意 , 聽 腳 步 聲 就 可 以 知 道 。', 'order': 7543, 'box': (71.8, 643.9, 460.2, 659.4), 'page_height': 842.0, 'glyph_text': '11. 有人得意,看背影就可以知道;有人失意,聽腳步聲就可以知道。', 'start_anchor': (7, 16, 0), 'end_anchor': (7, 16, 32)},
    {'index': 35, 'page': 7, 'text': '12. 人 類 的', 'order': 7577, 'box': (71.8, 660.3, 126.4, 675.0), 'page_height': 842.0, 'glyph_text': '12. 人類的', 'start_anchor': (7, 17, 0), 'end_anchor': (7, 17, 6)},
    {'index': 36, 'page': 7, 'text': '智', 'order': 7584, 'box': (127.9, 669.2, 139.6, 678.7), 'page_height': 842.0, 'glyph_text': None, 'start_anchor': None, 'end_anchor': None},
    {'index': 37, 'page': 7, 'text': '慧 ,', 'order': 7585, 'box': (138.5, 660.3, 160.7, 667.2), 'page_height': 842.0, 'glyph_text': None, 'start_anchor': None, 'end_anchor': None},
    {'index': 38, 'page': 7, 'text': '給', 'order': 7587, 'box': (166.2, 663.2, 177.9, 678.9), 'page_height': 842.0, 'glyph_text': '給', 'start_anchor': (7, 17, 10), 'end_anchor': (7, 17, 10)},
    {'index': 39, 'page': 7, 'text': '人 生 到 處 弄 些 虛 偽 的 花樣 兒 , 可 是', 'order': 7588, 'box': (180.0, 660.3, 372.5, 676.6), 'page_height': 842.0, 'glyph_text': '人生到處弄些虛偽的花樣兒,可是', 'start_anchor': (7, 17, 11), 'end_anchor': (7, 17, 25)},
    {'index': 40, 'page': 7, 'text': '這', 'order': 7603, 'box': (374.4, 662.7, 386.7, 678.7), 'page_height': 842.0, 'glyph_text': '這', 'start_anchor': (7, 17, 26), 'end_anchor': (7, 17, 26)},
    {'index': 41, 'page': 7, 'text': '麼', 'order': 7604, 'box': (388.0, 663.1, 399.4, 673.8), 'page_height': 842.0, 'glyph_text': '麼', 'start_anchor': (7, 17, 27), 'end_anchor': (7, 17, 27)},
    {'index': 42, 'page': 7, 'text': '討 人 喜 歡 。', 'order': 7605, 'box': (400.9, 660.3, 460.2, 679.4), 'page_height': 842.0, 'glyph_text': '討人喜歡。', 'start_anchor': (7, 17, 28), 'end_anchor': (7, 17, 32)},
    {'index': 43, 'page': 7, 'text': '更多資訊:國立成功大學林海音女士紀念特展「海音風華」 http://www.lib.ncku.edu.tw/service/ex tend/activities/2002linexhibit/index.html', 'order': 7612, 'box': (70.9, 696.3, 473.1, 728.7), 'page_height': 842.0, 'glyph_text': '更多資訊:國立成功大學林海音女士紀念特展「海音風華」  http://www.lib.ncku.edu.tw/service/extend/activities/2002linexhibit/index.html', 'start_anchor': (7, 19, 0), 'end_anchor': (7, 20, 78)},
]
