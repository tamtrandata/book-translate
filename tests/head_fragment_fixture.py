"""Real readings of the first two pages of the sample book (a Chinese PDF read by BabelDOC), as the reader stores them.

The long paragraphs are cut to their first characters: where a paragraph's box lies is all a test of grouping needs."""

from booktrans.paragraphs import Piece


def pieces(rows):
    return [Piece(page=r["page"], box=r["box"], order=r["order"], occurrence=r["index"], glyph_text=r["glyph_text"],
                  page_height=r["page_height"], start_anchor=r["start_anchor"], end_anchor=r["end_anchor"])
            for r in rows]


ROWS = [
    {'index': 5, 'page': 1, 'text': '一、', 'order': 84, 'box': (73.8, 293.9, 99.6, 300.4), 'page_height': 842.0, 'glyph_text': '一、', 'start_anchor': (7, 0, 0), 'end_anchor': (7, 0, 1)},
    {'index': 6, 'page': 1, 'text': '必讀理由', 'order': 86, 'box': (105.8, 288.6, 161.4, 300.9), 'page_height': 842.0, 'glyph_text': None, 'start_anchor': None, 'end_anchor': None},
    {'index': 15, 'page': 1, 'text': '二、作者簡介', 'order': 454, 'box': (73.8, 621.3, 163.8, 634.4), 'page_height': 842.0, 'glyph_text': '二、作者簡介', 'start_anchor': (17, 0, 0), 'end_anchor': (17, 0, 5)},
    {'index': 16, 'page': 1, 'text': '林 海', 'order': 499, 'box': (72.1, 647.1, 96.7, 660.6), 'page_height': 842.0, 'glyph_text': None, 'start_anchor': None, 'end_anchor': None},
    {'index': 17, 'page': 1, 'text': '林 海', 'order': 501, 'box': (72.1, 710.1, 96.7, 723.6), 'page_height': 842.0, 'glyph_text': None, 'start_anchor': None, 'end_anchor': None},
    {'index': 18, 'page': 1, 'text': '音 原 名 林 含 英,小名', 'order': 503, 'box': (70.1, 647.1, 521.5, 702.3), 'page_height': 842.0, 'glyph_text': None, 'start_anchor': None, 'end_anchor': None},
    {'index': 19, 'page': 1, 'text': '音 曾 先 後 就 讀 北 ', 'order': 605, 'box': (70.1, 710.1, 524.0, 765.1), 'page_height': 842.0, 'glyph_text': None, 'start_anchor': None, 'end_anchor': None},
    {'index': 20, 'page': 1, 'text': '閱讀地圖 城南舊事', 'order': 713, 'box': (71.1, 785.8, 175.7, 798.0), 'page_height': 842.0, 'glyph_text': None, 'start_anchor': None, 'end_anchor': None},
    {'index': 21, 'page': 1, 'text': '成功高中國文科', 'order': 776, 'box': (450.7, 788.4, 518.1, 796.3), 'page_height': 842.0, 'glyph_text': '成功高中國文科', 'start_anchor': (22, 1, 58), 'end_anchor': (22, 1, 64)},
    {'index': 23, 'page': 1, 'text': '- 1 -', 'order': 786, 'box': (289.3, 784.6, 306.0, 794.6), 'page_height': 842.0, 'glyph_text': '   - 1 -', 'start_anchor': (22, 1, 26), 'end_anchor': (22, 3, 4)},
    {'index': 1, 'page': 2, 'text': '- 2 -', 'order': 793, 'box': (289.3, 782.5, 306.0, 792.5), 'page_height': 842.0, 'glyph_text': '- 2 -', 'start_anchor': (0, 1, 0), 'end_anchor': (0, 1, 4)},
    {'index': 2, 'page': 2, 'text': '21 歲', 'order': 798, 'box': (73.2, 57.3, 99.4, 70.0), 'page_height': 842.0, 'glyph_text': None, 'start_anchor': None, 'end_anchor': None},
    {'index': 3, 'page': 2, 'text': '民 國', 'order': 801, 'box': (72.9, 120.3, 97.6, 134.4), 'page_height': 842.0, 'glyph_text': None, 'start_anchor': None, 'end_anchor': None},
    {'index': 4, 'page': 2, 'text': '林 海', 'order': 803, 'box': (72.1, 183.3, 96.7, 196.8), 'page_height': 842.0, 'glyph_text': None, 'start_anchor': None, 'end_anchor': None},
    {'index': 5, 'page': 2, 'text': '她 寫', 'order': 805, 'box': (72.4, 282.3, 97.3, 297.0), 'page_height': 842.0, 'glyph_text': None, 'start_anchor': None, 'end_anchor': None},
    {'index': 6, 'page': 2, 'text': '林海', 'order': 807, 'box': (72.1, 402.2, 96.7, 412.8), 'page_height': 842.0, 'glyph_text': None, 'start_anchor': None, 'end_anchor': None},
    {'index': 7, 'page': 2, 'text': '時,林海 音 和 夏 承 楹', 'order': 809, 'box': (70.5, 57.3, 524.4, 111.5), 'page_height': 842.0, 'glyph_text': None, 'start_anchor': None, 'end_anchor': None},
    {'index': 8, 'page': 2, 'text': '37 年 , 林 海 音 和', 'order': 901, 'box': (70.9, 120.3, 530.9, 175.2), 'page_height': 842.0, 'glyph_text': None, 'start_anchor': None, 'end_anchor': None},
    {'index': 9, 'page': 2, 'text': '音 女 士,人 人 稱 她「', 'order': 1005, 'box': (70.9, 183.3, 524.5, 273.5), 'page_height': 842.0, 'glyph_text': None, 'start_anchor': None, 'end_anchor': None},
    {'index': 10, 'page': 2, 'text': '的 小 說 和 散 文 如《', 'order': 1164, 'box': (70.1, 282.3, 524.9, 388.0), 'page_height': 842.0, 'glyph_text': None, 'start_anchor': None, 'end_anchor': None},
    {'index': 11, 'page': 2, 'text': '音,一生下來就預卜著不平凡的', 'order': 1356, 'box': (68.5, 399.3, 525.9, 453.6), 'page_height': 842.0, 'glyph_text': None, 'start_anchor': None, 'end_anchor': None},
    {'index': 12, 'page': 2, 'text': '三、內容提要', 'order': 1445, 'box': (73.8, 482.2, 163.8, 495.1), 'page_height': 842.0, 'glyph_text': '三、內容提要', 'start_anchor': (12, 0, 0), 'end_anchor': (12, 0, 5)},
    {'index': 16, 'page': 2, 'text': '閱讀地圖 城南舊事', 'order': 1907, 'box': (71.1, 785.8, 175.7, 797.2), 'page_height': 842.0, 'glyph_text': None, 'start_anchor': None, 'end_anchor': None},
    {'index': 17, 'page': 2, 'text': '成功高中國文科', 'order': 1970, 'box': (450.7, 788.4, 518.1, 796.3), 'page_height': 842.0, 'glyph_text': '成功高中國文科', 'start_anchor': (16, 1, 58), 'end_anchor': (16, 1, 64)},
]
