"""Offline checks on the public knowledge source builder."""
from pathlib import Path
import io
import os
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import kb_build as build
import kb_stage as stage


class SourceStage(unittest.TestCase):
    def test_pins(self):
        ref=build.tools()
        self.assertEqual(ref.LOCK['weknora']['commit'],stage.COMMIT)
        self.assertEqual(ref.LOCK['toolchain']['go']['version'],stage.GO)

    def test_no_unreviewed_paths(self):
        for bad in ('/abs','a/./v','p/..','./x','x//z','x/../y','a'+chr(92)+'b'):
            with self.assertRaises(ValueError):
                stage.clean_name(bad)

    def test_archives(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for i,(name,member,budget) in enumerate((
                    ('../outside',tarfile.REGTYPE,10),('top/other',tarfile.SYMTYPE,10),
                    ('top/file',tarfile.REGTYPE,1),('top/../escape',tarfile.REGTYPE,10))):
                archive=root/f'bad-{i}.tgz'
                with tarfile.open(archive,'w:gz') as tar:
                    obj=tarfile.TarInfo(name)
                    obj.type=member
                    obj.size=3
                    tar.addfile(obj,io.BytesIO(b'123'))
                with self.assertRaises(ValueError):
                    stage.extract(archive,root/'work','top',budget)
                self.assertFalse((root/'work').exists())

    def test_checksums(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'go.sum').write_text('module v0.1 h1:abc' + chr(10))
            blob={'module':{'version':'v0.1','sum':'h1:abc'}}
            build.check_sums(root,blob)
            blob['module']['sum']='h1:def'
            with self.assertRaises(ValueError):
                build.check_sums(root,blob)

    def test_fetch_is_separate(self):
        root=Path('/example')
        with patch.dict(os.environ,{'HTTPS_PROXY':'http://example.invalid','EXTRA_ENV':'x'}):
            a=build.environment(root,True)
            b=build.environment(root,False)
            self.assertNotIn('EXTRA_ENV',a)
            self.assertIn('HTTPS_PROXY',a)
            self.assertNotIn('HTTPS_PROXY',b)
            self.assertEqual(b['GOPROXY'],'off')
            self.assertEqual(b['GOVCS'],'*:off')
            self.assertIn('-mod=readonly',b['GOFLAGS'])
        with self.assertRaises(ValueError):
            build.invoke(root,root,'invalid',['build'],fetch=True)

    def test_shipped_source_allowlist(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name,url in [('tree.json','https://example.invalid/'),('tree.json',stage.ARCHIVE),('other',stage.RELEASES)]:
                with self.assertRaisesRegex(ValueError,'unregistered input'):
                    stage.public(root,name,url,5)
            (root/'real').mkdir()
            (root/'alias').symlink_to(root/'real')
            with self.assertRaisesRegex(ValueError,'extraction root'):
                stage.extract(root/'unused',root/'alias','top',0)
            (root/'tree.json').symlink_to(root/'real')
            with self.assertRaisesRegex(ValueError,'destination'):
                stage.public(root,'tree.json',stage.REPOSITORY+'trees/'+stage.TREE+'?recursive=1',5)

    def test_graph_has_no_build_directory_dependency(self):
        a={'module':('v1.0.0','one'),'main':('','a')}
        b={'main':('','b'),'module':('v1.0.0','two')}
        self.assertEqual(build.graph_identity(a),build.graph_identity(b))
        b['module']=('v1.1.0','one')
        self.assertNotEqual(build.graph_identity(a),build.graph_identity(b))

    def test_private_linux_layout_and_component_mutations(self):
        # Layout only. The inert placeholder is never executed.
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            for name in ('source/config','source/migrations','jieba/deps/cppjieba/dict'):
                folder=base/name
                folder.mkdir(parents=True)
                (folder/'item').write_bytes(name.encode())
            binary=base/'inert'
            binary.write_bytes(b'layout fixture only')
            dirs={'github.com/yanyiwu/gojieba':('test',str(base/'jieba'))}
            a,b=[build.stage_runtime(base,label,binary,dirs) for label in ('a','b')]
            self.assertEqual(a,b)
            dest=base/'runtime-a'
            (dest/'dict/item').write_bytes(b'changed')
            self.assertNotEqual(build.runtime_identity(dest),a)
            self.assertEqual(build.runtime_identity(base/'runtime-b'),b)
            (dest/'dict/alias').symlink_to(binary)
            with self.assertRaisesRegex(ValueError,'runtime type'):
                build.runtime_identity(dest)
            with self.assertRaises(FileExistsError):
                build.stage_runtime(base,'a',binary,dirs)

    def test_no_online_compile_or_private_identity(self):
        root=Path('/example')
        self.assertEqual(build.environment(root,False)['GOAUTH'],'off')
        self.assertEqual(build.environment(root,False)['CGO_CPPFLAGS'],'-I/headers')
        for cmd in [['mod','edit'],['list','-compiled'],['list','-deps','extra'],['build']]:
            with self.assertRaisesRegex(ValueError,'network scope'):
                build.invoke(root,root,'unused',cmd,fetch=True)
