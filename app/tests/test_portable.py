# -*- coding: utf-8 -*-
"""可移植回归套件（unittest，全部合成数据，离线可跑）。

运行：python app/tests/test_portable.py  或  python app/run_tests.py
覆盖：算法向量入口 / 分块一致性 / 三种密码端到端 / footer 解析统一 /
      覆盖冲突保护 / 凭据缓存 / ekey 缓存并发 / MP3 校验 / QRC 往返 /
      歌词嵌入无损 / 跨平台 import 守卫。
"""

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, HERE)

# 所有临时目录统一登记，测试结束一并删除（否则每轮回归都在 %TEMP% 留垃圾）
_TEMP_DIRS = []
_real_mkdtemp = tempfile.mkdtemp


def _tracked_mkdtemp(*args, **kwargs):
    d = _real_mkdtemp(*args, **kwargs)
    _TEMP_DIRS.append(d)
    return d


tempfile.mkdtemp = _tracked_mkdtemp


def tearDownModule():
    for d in _TEMP_DIRS:
        shutil.rmtree(d, ignore_errors=True)
    _TEMP_DIRS.clear()

import fixtures as fx
import batch
import ekey_fetch
import ekey_store
import flac_check
import lyrics
import qmc_core as q
import settings

# GUI 依赖是否可用（theme / gui 需要 customtkinter + tkinterdnd2）。
# 没有这些依赖时，涉及界面与主题的用例应跳过而非 ERROR——
# 否则任何只跑算法与批处理的 CI 都会看到红色失败。
try:
    import customtkinter  # noqa: F401
    import tkinterdnd2  # noqa: F401
    HAS_GUI = True
except Exception:
    HAS_GUI = False
NEED_GUI = '需要 customtkinter + tkinterdnd2（pip install -r requirements.txt）'


class TestCipher(unittest.TestCase):
    """密码正确性：整段 vs 分块（跨 0x7FFF / 0x1400 边界、非零偏移）。"""

    @classmethod
    def setUpClass(cls):
        cls.data = bytes((i * 131 + 17) & 0xFF for i in range(120000))
        cls.key100 = bytes(range(100))
        cls.key512 = bytes((i * 7 + 3) & 0xFF for i in range(512))

    def test_selftest_vectors(self):
        self.assertTrue(q.run_self_test())

    def _chunked(self, cipher, chunk):
        parts = [cipher.decrypt(self.data[o:o + chunk], o)
                 for o in range(0, len(self.data), chunk)]
        return b''.join(parts)

    def test_v1_chunked(self):
        whole = q.v1_decrypt(self.data)
        for cs in (7000, 32768, 10000):
            parts = [q._transform(self.data[o:o + cs], o, q.V1_STATIC_KEY)
                     for o in range(0, len(self.data), cs)]
            self.assertEqual(b''.join(parts), whole, 'v1 cs=%d' % cs)

    def test_map_chunked(self):
        c = q.QMC2Map(self.key100)
        whole = c.decrypt(self.data, 0)
        for cs in (7000, 32767, 32768, 10000):
            self.assertEqual(self._chunked(c, cs), whole, 'map cs=%d' % cs)

    def test_rc4_chunked(self):
        c = q.QMC2RC4(self.key512)
        whole = c.decrypt(self.data, 0)
        for cs in (10000, 4096, 5120, 12345):
            self.assertEqual(self._chunked(c, cs), whole, 'rc4 cs=%d' % cs)

    def test_tea_bad_padding_guard(self):
        # start > end 的畸形输入必须抛 ValueError 而非返回负切片
        with self.assertRaises(ValueError):
            q.tea_cbc_decrypt(b'\xff' * 16, b'0123456789abcdef')

    def test_ekey_b64_validate(self):
        with self.assertRaises(Exception):
            q.ekey_decrypt('!!not-base64!!@@')


class TestFooter(unittest.TestCase):
    def test_musicex_roundtrip(self):
        tail = os.urandom(512) + fx.make_musicex_footer()
        f = q.parse_footer(tail)
        self.assertIsNotNone(f)
        self.assertEqual(f.ftype, 'PcV2MusicEx')
        self.assertEqual(f.extra['mid'], '002MXZNu1GToOk')
        self.assertEqual(f.extra['media_filename'], 'M800002MXZNu1GToOk.mflac')
        self.assertEqual(f.extra['song_id'], 403778)
        self.assertEqual(f.size, 0xC0)

    def test_musicex_unicode_mid(self):
        tail = fx.make_musicex_footer(mid='测试MID0001', filename='资源文件.mgg')
        f = q.parse_footer(tail)
        self.assertEqual(f.extra['mid'], '测试MID0001')
        self.assertEqual(f.extra['media_filename'], '资源文件.mgg')

    def test_parsers_agree(self):
        tail = os.urandom(300) + fx.make_musicex_footer()
        info = ekey_fetch.parse_musicex_footer(tail)
        f = q.parse_footer(tail)
        self.assertEqual(info['media_mid'], f.extra['mid'])
        self.assertEqual(info['filename'], f.extra['media_filename'])
        self.assertEqual(info['song_id'], f.extra['song_id'])
        self.assertEqual(info['footer_size'], f.size)

    def test_non_musicex_returns_none(self):
        self.assertIsNone(ekey_fetch.parse_musicex_footer(b'OggS' + b'\x00' * 100))

    def test_zero_len_footer_not_qmc(self):
        self.assertIsNone(q.parse_footer(os.urandom(1000) + b'\x00' * 4))


class TestBatchE2E(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.mkdtemp(prefix='qmc_test_')
        self.src = fx.make_flac()

    def _write(self, name, data, sub=''):
        d = os.path.join(self.work, sub) if sub else self.work
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, name)
        with open(p, 'wb') as f:
            f.write(data)
        return p

    def test_three_ciphers_byte_identical(self):
        cases = [
            self._write('一.qmcflac', fx.enc_v1(self.src)),
            self._write('二.mflac', fx.enc_v2(self.src, bytes(range(100)))),
            self._write('三.mgg', fx.enc_v2(
                self.src, bytes((i * 7 + 3) & 0xFF for i in range(512)))),
        ]
        out = os.path.join(self.work, 'out')
        s = batch.run_batch(cases, out, auto_fetch=False)
        self.assertEqual(s['ok'], 3)
        self.assertEqual(s['fail'], 0)
        for r in s['results']:
            with open(r['output'], 'rb') as f:
                self.assertEqual(f.read(), self.src, r['name'])

    def test_overwrite_same_name_no_clobber(self):
        """P1：不同目录同名歌曲 + 覆盖 → 第二首不得顶掉第一首。"""
        a = self._write('同名.qmcflac', fx.enc_v1(self.src), sub='A')
        src2 = fx.make_flac(seed=b'\x22')
        b = self._write('同名.qmcflac', fx.enc_v1(src2), sub='B')
        out = os.path.join(self.work, 'out')
        s = batch.run_batch([a, b], out, auto_fetch=False, overwrite=True)
        self.assertEqual(s['ok'], 1)
        self.assertEqual(s['warn'], 1)
        self.assertEqual(s['fail'], 0)
        outs = {r['output'] for r in s['results']}
        self.assertEqual(len(outs), 2, '两份输出必须并存')
        contents = set()
        for p in outs:
            with open(p, 'rb') as f:
                contents.add(f.read())
        self.assertEqual(contents, {self.src, src2})

    def test_overwrite_rerun_replaces(self):
        """同一来源重跑覆盖：正常替换，不误报冲突。"""
        a = self._write('歌.qmcflac', fx.enc_v1(self.src))
        out = os.path.join(self.work, 'out')
        s1 = batch.run_batch([a], out, auto_fetch=False, overwrite=True)
        s2 = batch.run_batch([a], out, auto_fetch=False, overwrite=True)
        self.assertEqual((s1['ok'], s2['ok'], s2['warn']), (1, 1, 0))
        self.assertEqual(len(os.listdir(out)), 1)

    def test_needkey_musicex_offline(self):
        p = self._write('新.mflac', os.urandom(4096) + fx.make_musicex_footer())
        s = batch.run_batch([p], os.path.join(self.work, 'out'), auto_fetch=False)
        self.assertEqual(s['needkey'], 1)
        self.assertIn('自动获取密钥', s['results'][0]['err'])


class TestCheckAudio(unittest.TestCase):
    def test_mp3_needs_frame_chain(self):
        ok, info = flac_check.check_audio(fx.make_mp3())
        self.assertTrue(ok)
        self.assertEqual(info, 'MP3')

    def test_single_sync_word_rejected(self):
        # 仅一个同步字 + 乱码：旧实现会误判 MP3，现在必须拒绝
        ok, _ = flac_check.check_audio(b'\xff\xfb\x90\x00' + bytes(range(200)) * 4)
        self.assertFalse(ok)

    def test_flac_and_ogg(self):
        ok, info = flac_check.check_audio(fx.make_flac())
        self.assertTrue(ok)
        self.assertIn('FLAC', info)
        ok, info = flac_check.check_audio(fx.make_ogg_vorbis())
        self.assertTrue(ok)
        self.assertIn('OGG', info)


class TestCredentialsCache(unittest.TestCase):
    def setUp(self):
        ekey_fetch.invalidate_credentials()
        self._orig = (ekey_fetch.read_uin, ekey_fetch.get_authst_from_cookie_files)
        self.calls = 0

        def fake_uin():
            return '123456'

        def fake_cookie():
            self.calls += 1
            return 'A' * 40 + '=='

        ekey_fetch.read_uin = fake_uin
        ekey_fetch.get_authst_from_cookie_files = fake_cookie

    def tearDown(self):
        ekey_fetch.read_uin, ekey_fetch.get_authst_from_cookie_files = self._orig
        ekey_fetch.invalidate_credentials()

    def test_cached_across_calls(self):
        for _ in range(5):
            uin, authst, src = ekey_fetch.get_credentials()
        self.assertEqual(self.calls, 1, '5 次取凭据只应提取 1 次')
        self.assertEqual(src, 'cookie')

    def test_invalidate_forces_refetch(self):
        ekey_fetch.get_credentials()
        ekey_fetch.invalidate_credentials()
        ekey_fetch.get_credentials()
        self.assertEqual(self.calls, 2)


class TestEkeyStore(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.mkdtemp(prefix='qmc_store_')
        self._orig = ekey_store._store_path
        ekey_store._store_path = lambda: os.path.join(self.work, 'cache.json')
        ekey_store._mem['sig'] = None
        ekey_store._mem['data'] = {}

    def tearDown(self):
        ekey_store._store_path = self._orig
        ekey_store._mem['sig'] = None
        ekey_store._mem['data'] = {}

    def test_put_get_aliases(self):
        ekey_store.put('EK1', 'name.mflac', 'MID001')
        self.assertEqual(ekey_store.get('name.mflac'), 'EK1')
        self.assertEqual(ekey_store.get('MID001'), 'EK1')
        self.assertIsNone(ekey_store.get('absent'))

    def test_cross_process_merge(self):
        """子进程写入后，本进程 put 必须合并而非覆盖丢更新。"""
        ekey_store.put('EK_A', 'songA')
        code = (
            'import sys; sys.path.insert(0, %r); import ekey_store; '
            'ekey_store._store_path = lambda: %r; '
            'ekey_store.put("EK_B", "songB")'
        ) % (APP, os.path.join(self.work, 'cache.json'))
        subprocess.run([sys.executable, '-I', '-c', code], check=True, timeout=30)
        # 本进程 mtime 缓存应感知外部写入
        self.assertEqual(ekey_store.get('songB'), 'EK_B')
        ekey_store.put('EK_C', 'songC')
        self.assertEqual(ekey_store.get('songA'), 'EK_A')
        self.assertEqual(ekey_store.get('songB'), 'EK_B')
        self.assertEqual(ekey_store.get('songC'), 'EK_C')


class TestLyrics(unittest.TestCase):
    QRC = ('<?xml version="1.0" encoding="utf-8"?>'
           '<QrcInfos><LyricInfo>'
           '<Lyric_1 LyricType="1" LyricContent="[ti:测试歌]\n[ar:歌手]\n'
           '[1000,1000]第一(1000,500)句(1500,500)\n[2000,1000]第二句\n"/>'
           '</LyricInfo></QrcInfos>')

    def test_qrc_roundtrip(self):
        enc = fx.encrypt_qrc(self.QRC, lyrics.QRC_KEY)
        dec = lyrics.qrc_decrypt_hex(enc)
        self.assertEqual(dec, self.QRC)

    def test_qrc_to_lrc(self):
        tags, lrc, inst = lyrics.qrc_to_lrc(self.QRC)
        self.assertFalse(inst)
        self.assertEqual(tags['ti'], '测试歌')
        self.assertIn('[00:01.00]第一句', lrc)
        self.assertIn('[00:02.00]第二句', lrc)

    def test_embed_flac_audio_unchanged(self):
        work = tempfile.mkdtemp(prefix='qmc_lyr_')
        p = os.path.join(work, 't.flac')
        src = fx.make_flac()
        with open(p, 'wb') as f:
            f.write(src)
        md5_before = flac_check.flac_audio_md5(src)
        fields = lyrics.embed_lyrics(p, '[00:01.00]你好\n[00:02.00]世界')
        self.assertEqual(fields, ['LYRICS', 'UNSYNCEDLYRICS'])
        with open(p, 'rb') as f:
            after = f.read()
        self.assertEqual(flac_check.flac_audio_md5(after), md5_before)
        # 音频帧数据（尾部 8192 字节）位级不变
        self.assertEqual(after[-8192:], src[-8192:])
        import mutagen.flac
        f = mutagen.flac.FLAC(p)
        self.assertIn('你好', f['LYRICS'][0])


class TestSettings(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.mkdtemp(prefix='qmc_set_')
        self._orig = settings._path
        settings._path = lambda: os.path.join(self.work, 'settings.json')

    def tearDown(self):
        settings._path = self._orig

    def test_roundtrip(self):
        settings.save({'appearance': 'light', 'out_mode': 'custom',
                       'out_dir': self.work, 'overwrite': True})
        s = settings.load()
        self.assertEqual(s['appearance'], 'light')
        self.assertEqual(s['out_mode'], 'custom')
        self.assertTrue(s['overwrite'])
        self.assertTrue(s['auto_fetch'])  # 未写的键保持默认

    def test_corrupt_falls_back(self):
        with open(settings._path(), 'w') as f:
            f.write('{broken')
        self.assertEqual(settings.load()['appearance'], 'light')

    def test_bad_values_ignored(self):
        settings.save({'overwrite': 'yes', 'appearance': 'neon', 'unknown': 1})
        s = settings.load()
        self.assertFalse(s['overwrite'])
        self.assertEqual(s['appearance'], 'light')
        self.assertNotIn('unknown', s)


class TestManualKey(unittest.TestCase):
    """手动 EKey / STag 放行（v1.2 高级选项链路）。"""

    def setUp(self):
        self.work = tempfile.mkdtemp(prefix='qmc_mk_')
        self.src = fx.make_flac()
        self.key = bytes(range(100))

    def _musicex_no_key(self):
        p = os.path.join(self.work, '手动.mflac')
        with open(p, 'wb') as f:
            f.write(q.make_qmc2_cipher(self.key).decrypt(self.src, 0)
                    + fx.make_musicex_footer())
        return p

    def test_manual_ekey_decrypts_musicex(self):
        p = self._musicex_no_key()
        s = batch.run_batch([p], os.path.join(self.work, 'out'),
                            auto_fetch=False, manual_ekey=fx.ekey_wrap(self.key))
        self.assertEqual(s['ok'], 1, s['results'][0]['err'])
        with open(s['results'][0]['output'], 'rb') as f:
            self.assertEqual(f.read(), self.src)

    def test_stag_blocked_without_key(self):
        p = os.path.join(self.work, '安卓.mflac')
        csv = b'123456,2,002MXZNu1GToOk'
        with open(p, 'wb') as f:
            f.write(os.urandom(4096) + csv + len(csv).to_bytes(4, 'big') + b'STag')
        s = batch.run_batch([p], os.path.join(self.work, 'out'), auto_fetch=False)
        self.assertEqual(s['fail'], 1)
        self.assertIn('STag', s['results'][0]['err'])

    def test_stag_passes_with_manual_ekey(self):
        p = os.path.join(self.work, '安卓2.mflac')
        csv = b'123456,2,002MXZNu1GToOk'
        enc = q.make_qmc2_cipher(self.key).decrypt(self.src, 0)
        with open(p, 'wb') as f:
            f.write(enc + csv + len(csv).to_bytes(4, 'big') + b'STag')
        s = batch.run_batch([p], os.path.join(self.work, 'out'),
                            auto_fetch=False, manual_ekey=fx.ekey_wrap(self.key))
        self.assertEqual(s['ok'], 1, s['results'][0]['err'])
        with open(s['results'][0]['output'], 'rb') as f:
            self.assertEqual(f.read(), self.src)


class TestMp3Lyrics(unittest.TestCase):
    LRC = '[ti:测试]\n[00:01.00]第一句\n[00:02.50]第二句'

    def test_lrc_to_sylt(self):
        ev = lyrics.lrc_to_sylt(self.LRC)
        self.assertEqual(ev, [('第一句', 1000), ('第二句', 2500)])

    def test_embed_mp3_audio_unchanged(self):
        work = tempfile.mkdtemp(prefix='qmc_mp3_')
        p = os.path.join(work, 't.mp3')
        src = fx.make_mp3()
        with open(p, 'wb') as f:
            f.write(src)
        fields = lyrics.embed_lyrics(p, self.LRC)
        self.assertEqual(fields, ['USLT', 'SYLT'])
        with open(p, 'rb') as f:
            after = f.read()
        self.assertTrue(after.endswith(src), '音频帧必须位级不变（ID3 只加在头部）')
        from mutagen.mp3 import MP3
        f = MP3(p)
        self.assertIn('第一句', str(f.tags.getall('USLT')[0]))
        sylt = f.tags.getall('SYLT')[0]
        self.assertEqual(sylt.text, [('第一句', 1000), ('第二句', 2500)])

    def test_read_mp3_tags(self):
        work = tempfile.mkdtemp(prefix='qmc_mp3t_')
        p = os.path.join(work, 't.mp3')
        with open(p, 'wb') as f:
            f.write(fx.make_mp3())
        from mutagen.mp3 import MP3
        from mutagen.id3 import TIT2
        f = MP3(p)
        f.add_tags()
        f.tags.add(TIT2(encoding=3, text=['歌名']))
        f.save()
        tags = lyrics.read_flac_tags(p)
        self.assertEqual(tags['title'], '歌名')


class TestConcurrency(unittest.TestCase):
    def test_parallel_same_stem_no_clobber(self):
        """并发 + 同名 + 覆盖：O_EXCL 占位与目标表锁保证两份输出并存。"""
        work = tempfile.mkdtemp(prefix='qmc_par_')
        srcs = [fx.make_flac(seed=bytes([0x40 + i])) for i in range(4)]
        paths = []
        for i, s in enumerate(srcs):
            d = os.path.join(work, 'd%d' % i)
            os.makedirs(d)
            p = os.path.join(d, '同名.qmcflac')
            with open(p, 'wb') as f:
                f.write(fx.enc_v1(s))
            paths.append(p)
        out = os.path.join(work, 'out')
        prog_idx = set()

        def prog(done, total, idx):
            prog_idx.add(idx)

        s = batch.run_batch(paths, out, auto_fetch=False, overwrite=True,
                            jobs=4, on_progress=prog)
        self.assertEqual(s['ok'] + s['warn'], 4)
        self.assertEqual(s['fail'], 0)
        outs = [r['output'] for r in s['results']]
        self.assertEqual(len(set(outs)), 4, '四份输出必须互不相同')
        contents = set()
        for p in outs:
            with open(p, 'rb') as f:
                contents.add(f.read())
        self.assertEqual(contents, set(srcs))
        self.assertEqual(prog_idx, {0, 1, 2, 3}, '进度回调须带各自文件序号')

    def test_parallel_results_ordered(self):
        work = tempfile.mkdtemp(prefix='qmc_ord_')
        paths = []
        for i in range(6):
            p = os.path.join(work, '歌%d.qmcflac' % i)
            with open(p, 'wb') as f:
                f.write(fx.enc_v1(fx.make_flac(seed=bytes([0x50 + i]))))
            paths.append(p)
        s = batch.run_batch(paths, os.path.join(work, 'out'),
                            auto_fetch=False, jobs=3)
        self.assertEqual([r['name'] for r in s['results']],
                         [os.path.basename(p) for p in paths])


class TestStoreEviction(unittest.TestCase):
    def test_evict_oldest(self):
        work = tempfile.mkdtemp(prefix='qmc_ev_')
        orig_path, orig_max = ekey_store._store_path, ekey_store._MAX_ENTRIES
        ekey_store._store_path = lambda: os.path.join(work, 'c.json')
        ekey_store._MAX_ENTRIES = 10
        ekey_store._mem['sig'] = None
        try:
            for i in range(12):
                ekey_store.put('EK%d' % i, 'k%d' % i)
            self.assertIsNone(ekey_store.get('k0'))
            self.assertIsNone(ekey_store.get('k1'))
            self.assertEqual(ekey_store.get('k11'), 'EK11')
        finally:
            ekey_store._store_path, ekey_store._MAX_ENTRIES = orig_path, orig_max
            ekey_store._mem['sig'] = None


class TestLegacyCliConverged(unittest.TestCase):
    def test_qmc_core_cli_streams_via_batch(self):
        work = tempfile.mkdtemp(prefix='qmc_cli_')
        src = fx.make_flac(seed=b'\x66')
        p = os.path.join(work, '收敛.qmcflac')
        with open(p, 'wb') as f:
            f.write(fx.enc_v1(src))
        out = os.path.join(work, 'out')
        rc = q.main([p, '-o', out])
        self.assertEqual(rc, 0)
        with open(os.path.join(out, '收敛.flac'), 'rb') as f:
            self.assertEqual(f.read(), src)
        self.assertFalse(hasattr(q, '_process_one'), '整文件读内存路径应已删除')


class TestPolish(unittest.TestCase):
    """第 17 轮小优化：嗅探早退 / 网络重试 / 取词取消 / 几何记忆。"""

    def test_mp3_scan_early_exit_equivalent(self):
        mp3 = fx.make_mp3(frames=20)
        self.assertGreaterEqual(q._scan_for_mp3(mp3), 3)
        self.assertEqual(q._scan_for_mp3(fx.make_mp3(frames=2)), 2)
        self.assertEqual(q._scan_for_mp3(b''), 0)
        garbage = bytes((i * 97 + 13) & 0xFF for i in range(4096))
        self.assertLess(q._scan_for_mp3(garbage), 3)

    def test_post_musicu_retries_transient(self):
        import urllib.error
        calls = []

        def fake_urlopen(req, timeout=None):
            calls.append(1)
            if len(calls) == 1:
                raise urllib.error.URLError('timed out')

            class R:
                def read(self):
                    return b'{"code":0}'

                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False
            return R()

        orig = ekey_fetch.urllib.request.urlopen
        ekey_fetch.urllib.request.urlopen = fake_urlopen
        try:
            out = ekey_fetch._post_musicu({}, 'm', 'M', {})
            self.assertEqual(out, {'code': 0})
            self.assertEqual(len(calls), 2, '瞬时失败应重试一次')
        finally:
            ekey_fetch.urllib.request.urlopen = orig

    def test_post_musicu_no_retry_on_4xx(self):
        import urllib.error
        calls = []

        def fake_urlopen(req, timeout=None):
            calls.append(1)
            raise urllib.error.HTTPError('u', 403, 'forbidden', {}, None)

        orig = ekey_fetch.urllib.request.urlopen
        ekey_fetch.urllib.request.urlopen = fake_urlopen
        try:
            with self.assertRaises(ekey_fetch.EkeyFetchError):
                ekey_fetch._post_musicu({}, 'm', 'M', {})
            self.assertEqual(len(calls), 1, '4xx 不得重试')
        finally:
            ekey_fetch.urllib.request.urlopen = orig

    def test_lyric_fetch_cancel(self):
        ev = threading.Event()
        ev.set()
        with self.assertRaises(lyrics.LyricError):
            lyrics.fetch_lyric_online('002MXZNu1GToOk', cancel=ev)

    def test_geometry_setting_validated(self):
        work = tempfile.mkdtemp(prefix='qmc_geo_')
        orig = settings._path
        settings._path = lambda: os.path.join(work, 's.json')
        try:
            settings.save({'geometry': '1000x900+50+60'})
            self.assertEqual(settings.load()['geometry'], '1000x900+50+60')
            settings.save({'geometry': 'rm -rf /'})
            self.assertEqual(settings.load()['geometry'], '')
        finally:
            settings._path = orig


class TestSettingsMigration(unittest.TestCase):
    """v1.3(深色默认) → v1.4(暖白默认) 的配置迁移。"""

    def setUp(self):
        import json
        self._json = json
        self.work = tempfile.mkdtemp(prefix='qmc_mig_')
        self._orig = settings._path
        self.path = os.path.join(self.work, 'settings.json')
        settings._path = lambda: self.path

    def tearDown(self):
        settings._path = self._orig

    def _write(self, data):
        with open(self.path, 'w', encoding='utf-8') as f:
            self._json.dump(data, f)

    def test_old_user_migrates_to_warm_white(self):
        self._write({'appearance': 'dark', 'jobs': 1, 'geometry': '900x920'})
        self.assertEqual(settings.load()['appearance'], 'light',
                         'v1.3 老用户应迁移到暖白默认')

    def test_new_user_choice_respected(self):
        settings.save({'appearance': 'dark'})     # 写入 schema=2
        self.assertEqual(settings.load()['appearance'], 'dark',
                         '新版用户主动选深色必须尊重')

    def test_migration_preserves_other_settings(self):
        self._write({'appearance': 'dark', 'out_dir': r'D:\Out',
                     'overwrite': True, 'jobs': 3})
        s = settings.load()
        self.assertEqual(s['appearance'], 'light')
        self.assertEqual(s['out_dir'], r'D:\Out')
        self.assertTrue(s['overwrite'])
        self.assertEqual(s['jobs'], 3)


class TestTheme(unittest.TestCase):
    """暖白设计系统：令牌完整性、WCAG 对比度、暖调底色。"""

    def test_all_tokens_present(self):
        import theme as T
        self.assertEqual(set(T.LIGHT), set(T.DARK), '两套色板令牌必须一一对应')

    def test_contrast_wcag(self):
        import theme as T

        def lum(h):
            h = h.lstrip('#')
            r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))

            def f(c):
                return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
            return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)

        def ratio(a, b):
            la, lb = lum(a), lum(b)
            hi, lo = max(la, lb), min(la, lb)
            return (hi + 0.05) / (lo + 0.05)

        for pal_name, pal in (('light', T.LIGHT), ('dark', T.DARK)):
            self.assertGreaterEqual(ratio(pal['text'], pal['surface']), 4.5,
                                    '%s 主文字对比度' % pal_name)
            self.assertGreaterEqual(ratio(pal['text_secondary'], pal['surface']),
                                    4.5, '%s 次要文字对比度' % pal_name)
            self.assertGreaterEqual(ratio(pal['text_muted'], pal['surface']),
                                    3.0, '%s 弱化文字对比度' % pal_name)
            self.assertGreaterEqual(ratio(pal['accent_text'], pal['accent']),
                                    4.5, '%s 主按钮对比度' % pal_name)

    def test_warm_base_is_warm(self):
        """暖白底：R > G > B（暖调），且足够亮（暖白而非米黄）。"""
        import theme as T
        h = T.LIGHT['bg'].lstrip('#')
        r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
        self.assertGreater(r, g)
        self.assertGreater(g, b)
        self.assertGreater(r, 235, '底色应足够亮')

    def test_card_lighter_than_page(self):
        """层次：卡片面必须比页面底色更亮（纸面浮起）。"""
        import theme as T
        self.assertGreater(T.LIGHT['surface'], T.LIGHT['bg'])


class TestCoverageGaps(unittest.TestCase):
    """补齐旧脚本中仍具价值、但可移植套件原先缺的两项。"""

    def test_mflach_is_enumerated(self):
        """.mflach 等少见扩展名必须被 collect_files 识别（曾漏枚举）。"""
        work = tempfile.mkdtemp(prefix='qmc_enum_')
        names = ['a.mflach', 'b.mggl', 'c.qmc8', 'd.bkcflac', 'e.666c6163',
                 'f.txt', 'g.flac']
        for n in names:
            with open(os.path.join(work, n), 'wb') as f:
                f.write(b'x')
        found = batch.collect_files([work])
        got = {os.path.basename(p) for p in found}
        self.assertIn('a.mflach', got)
        self.assertIn('b.mggl', got)
        self.assertIn('c.qmc8', got)
        self.assertIn('d.bkcflac', got)
        self.assertIn('e.666c6163', got)
        self.assertNotIn('f.txt', got, '非 QMC 扩展名不应被枚举')
        self.assertNotIn('g.flac', got, '已解密音频不应被重复处理')

    def test_count_gen_invalidates_stale_stats(self):
        """统计代数：清空后推进，旧代数的统计结果不得回写。"""
        if not HAS_GUI:
            self.skipTest(NEED_GUI)
        import settings
        work = tempfile.mkdtemp(prefix='qmc_gen_')
        orig = settings._path
        settings._path = lambda: os.path.join(work, 's.json')
        try:
            from gui import App
            app = App()
            app.update()
            d = os.path.join(work, 'd')
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, 'x.mflac'), 'wb') as f:
                f.write(b'x')
            app.add_inputs([d])
            gen_before = app._count_gen
            app._clear_files()
            self.assertEqual(app._count_gen, gen_before + 1,
                             '清空必须推进代数')
            # 旧代数事件应被忽略
            app.count_label.configure(text='已选 0 项')
            app._handle_event(('count', gen_before, 99, 5))
            self.assertIn('0 项', app.count_label.cget('text'),
                          '旧代数统计不得覆盖当前显示')
            # 当前代数正常写入
            app._handle_event(('count', app._count_gen, 3, 2))
            self.assertIn('3', app.count_label.cget('text'))
            app.destroy()
        finally:
            settings._path = orig


class TestGlobalStateLifecycle(unittest.TestCase):
    """全局占位表生命周期：不得跨调用/跨批累积（曾导致选名不断跳号）。"""

    def setUp(self):
        self.work = tempfile.mkdtemp(prefix='qmc_life_')
        self.src = fx.make_flac()

    def _mk(self, name, seed=b''):
        p = os.path.join(self.work, name)
        with open(p, 'wb') as f:
            f.write(fx.enc_v1(fx.make_flac(seed=seed)))
        return p

    def test_standalone_call_leaves_no_residue(self):
        p = self._mk('a.qmcflac')
        q.decrypt_file_streaming(p, self.work)
        self.assertEqual(len(batch._RESERVED), 0, '独立调用不得残留占位登记')
        self.assertEqual(len(batch._BASE_CLAIMED), 0, '独立调用不得残留基名登记')

    def test_cancel_leaves_no_residue(self):
        p = self._mk('b.qmcflac')
        ev = threading.Event()
        ev.set()
        with self.assertRaises(q.DecryptError):
            q.decrypt_file_streaming(p, self.work, cancel=ev)
        self.assertEqual(len(batch._RESERVED), 0, '取消不得残留占位登记')

    def test_batch_clears_tables_after_run(self):
        paths = [self._mk('m%d.qmcflac' % i, bytes([0x90 + i])) for i in range(3)]
        s = batch.run_batch(paths, os.path.join(self.work, 'out'),
                            auto_fetch=False, jobs=3)
        self.assertEqual(s['ok'], 3)
        self.assertEqual(len(batch._RESERVED), 0)
        self.assertEqual(len(batch._BASE_CLAIMED), 0)
        self.assertFalse(batch._BATCH_ACTIVE, '批结束后必须复位标志')

    def test_repeated_same_dir_no_name_drift(self):
        """同目录反复独立解密：每次都应用基名，不得因残留而不断跳号。"""
        for i in range(5):
            p = self._mk('same%d.qmcflac' % i, bytes([0xA0 + i]))
            out, ext, _ = q.decrypt_file_streaming(p, self.work)
            self.assertEqual(os.path.basename(str(out)),
                             'same%d.%s' % (i, ext),
                             '第 %d 次输出名不应带序号后缀' % (i + 1))


class TestEkeyDbRobustness(unittest.TestCase):
    """密钥库读取的容错：坏路径/非 SQLite 都不得抛异常打断批量任务。"""

    def test_missing_db_returns_empty(self):
        self.assertEqual(q._all_ekeys_from_db('/nonexistent/x.db'), [])
        self.assertIsNone(q.lookup_ekey_from_db('/nonexistent/x.db', 'a.mflac'))

    def test_non_sqlite_file_returns_empty(self):
        work = tempfile.mkdtemp(prefix='qmc_baddb_')
        p = os.path.join(work, 'bad.db')
        with open(p, 'wb') as f:
            f.write(b'not a sqlite database' * 20)
        self.assertEqual(q._all_ekeys_from_db(p), [])
        self.assertIsNone(q.lookup_ekey_from_db(p, 'a.mflac'))

    def test_all_three_tables_read(self):
        import sqlite3
        work = tempfile.mkdtemp(prefix='qmc_gooddb_')
        p = os.path.join(work, 'good.db')
        conn = sqlite3.connect(p)
        conn.execute('CREATE TABLE audio_file_ekey_table(file_path TEXT, ekey TEXT)')
        conn.execute("INSERT INTO audio_file_ekey_table VALUES('/x/a.mflac','EK1')")
        conn.execute('CREATE TABLE EKeyFileInfo(filePath TEXT, eKey TEXT)')
        conn.execute("INSERT INTO EKeyFileInfo VALUES('/x/b.mgg','EK2')")
        conn.execute('CREATE TABLE p2p_cache_info_table(file_id TEXT, ekey TEXT)')
        conn.execute("INSERT INTO p2p_cache_info_table VALUES('AIM9.mflac','EK3')")
        conn.commit()
        conn.close()
        rows = dict(q._all_ekeys_from_db(p))
        self.assertEqual(rows.get('a.mflac'), 'EK1')
        self.assertEqual(rows.get('b.mgg'), 'EK2')
        self.assertEqual(rows.get('AIM9.mflac'), 'EK3', 'p2p 表必须被读取')

    def test_try_all_ekeys_never_raises(self):
        self.assertIsNone(q._try_all_ekeys('/nonexistent/x.db', bytes(100)))


class TestReplaceFailReason(unittest.TestCase):
    """覆盖失败原因细分（问题清单：os.replace 错误细分）。"""

    def setUp(self):
        self.work = tempfile.mkdtemp(prefix='qmc_replace_')
        self.target = os.path.join(self.work, '歌.flac')
        with open(self.target, 'wb') as f:
            f.write(b'x')

    def tearDown(self):
        try:
            os.chmod(self.target, 0o666)
        except OSError:
            pass

    def _winerr(self, code):
        e = OSError(13, 'denied')
        e.winerror = code
        return e

    def test_sharing_violation_is_in_use(self):
        for code in (32, 33):
            msg = batch._replace_fail_reason(self._winerr(code), self.target)
            self.assertIn('正被其他程序使用', msg)

    def test_readonly_target(self):
        os.chmod(self.target, 0o444)
        if os.access(self.target, os.W_OK):
            self.skipTest('当前账户无视只读位（如 root）')
        msg = batch._replace_fail_reason(PermissionError(13, 'denied'),
                                         self.target)
        self.assertIn('只读', msg)

    def test_ambiguous_permission_lists_both(self):
        msg = batch._replace_fail_reason(PermissionError(13, 'denied'),
                                         self.target)
        self.assertIn('可能正在播放', msg)
        self.assertIn('写入权限', msg)

    def test_other_oserror_keeps_detail(self):
        msg = batch._replace_fail_reason(OSError(28, 'No space left'),
                                         self.target)
        self.assertIn('No space left', msg)


class TestPlatformGuard(unittest.TestCase):
    def test_import_without_windows_init(self):
        """ekey_fetch 可在无 kernel32 绑定的情况下 import（跨平台前提）。"""
        code = ('import sys; sys.path.insert(0, %r); import ekey_fetch; '
                'assert ekey_fetch._k32 is None; print("ok")') % APP
        r = subprocess.run([sys.executable, '-I', '-c', code],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == '__main__':
    unittest.main(verbosity=2)