# hanviet.json

Bảng âm Hán Việt cho từng chữ Hán: `{"chữ": ["âm 1", "âm 2", ...]}`, có cả chữ phồn thể và giản thể.
App dùng bảng này để sửa tên riêng mà AI phiên âm sai (vd 土总 → "sếp Thổ", không phải "sếp Tô").

Nguồn:

- Âm Hán Việt theo chữ phồn thể: gói npm `hanviet-pinyin-words` 2.1.7 (file `src/hanvietData.js`),
  https://github.com/ph0ngp/hanviet-pinyin-words. Giấy phép MIT:

  > Copyright (c) 2024 Phong Phan
  >
  > Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
  > documentation files (the "Software"), to deal in the Software without restriction, including without limitation
  > the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and
  > to permit persons to whom the Software is furnished to do so, subject to the following conditions:
  >
  > The above copyright notice and this permission notice shall be included in all copies or substantial portions
  > of the Software.
  >
  > THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO
  > THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
  > AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF
  > CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS
  > IN THE SOFTWARE.

- Chữ giản thể → phồn thể (để tra được chữ giản thể): `opencc/dictionary/STCharacters.txt` của gói PyPI
  `opencc-python-reimplemented` 0.1.7 (dữ liệu của dự án OpenCC), giấy phép Apache License 2.0,
  https://www.apache.org/licenses/LICENSE-2.0. Đã chuyển thành: chữ giản thể nhận các âm của chữ phồn thể tương ứng.
