import copy,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import brand_profile as bp
from source_identity import parse_endpoint
from retry_plan import plan_digest
def example(repo="owner/studio-a",project="studio-a",enabled=True):
    return dict(version=1,project_id=project,repository=repo,enabled=enabled,name="Studio A",website="https://studio-a.example" if enabled else "",speaker="Studio A",series="KIẾN THỨC MỖI NGÀY",cta_heading="THEO DÕI",cta_detail="Cập nhật nội dung hữu ích",cta_label="TÌM HIỂU THÊM",hashtags=["#StudioA"],palette=dict(top="#101020",bottom="#253040",accent="#AACCEE",highlight="#FFDD99",text="#FFFFFF",muted="#CCDDEE",panel="#181818",line="#586677"))
class BrandTests(unittest.TestCase):
    def fixture(self,p):
        d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup);f=Path(d.name)/"brand.json";f.write_text(json.dumps(p));return f
    def test_unknown_disabled_rejected(self):
        p=example(enabled=False)
        with patch.object(bp,'BRAND',self.fixture(p)),patch.dict('os.environ',{'GITHUB_REPOSITORY':p['repository']}):
            self.assertFalse(bp.configured()['enabled'])
            with self.assertRaises(ValueError):bp.bind_job({'operation':'prepare'})
    def test_digest_and_clip_brand_gate(self):
        p=example();f=self.fixture(p)
        with patch.object(bp,'BRAND',f),patch.dict('os.environ',{'GITHUB_REPOSITORY':p['repository']}):
            job=dict(operation='cut',aspect='vertical',refresh_subtitles=True,clips=[dict(style='pro',layout='full')])
            bp.bind_job(job);bp.validate_job(job);h=plan_digest(job)
            job['clips'][0]['brand']='another.example'
            with self.assertRaises(ValueError):bp.validate_job(job)
            job['clips'][0].pop('brand');p['cta_detail']='Nội dung mới';f.write_text(json.dumps(p))
            with self.assertRaises(ValueError):bp.validate_job(job)
            self.assertEqual(h,plan_digest(job))
    def test_cross_project_identity(self):
        p=example()
        with patch.object(bp,'BRAND',self.fixture(p)),patch.dict('os.environ',{'GITHUB_REPOSITORY':'owner/studio-b'}):
            with self.assertRaises(ValueError):bp.configured()
        with self.assertRaises(ValueError):parse_endpoint('https://github.com/owner/studio-b/releases/download/src-new/source.mp4',p['repository'])
    def test_validate_unsafe_color_and_site(self):
        p=example();p['website']='https://user:pass@example.org'
        with self.assertRaises(ValueError):bp.read_profile(self.fixture(p))
        p=example();p['palette']['text']='#181818'
        with self.assertRaises(ValueError):bp.read_profile(self.fixture(p))
    def test_project_render_distinct(self):
        from shorts_pro import background,outro_card
        from PIL import Image,ImageChops
        p=example();f=self.fixture(p)
        with tempfile.TemporaryDirectory() as d,patch.object(bp,'BRAND',f),patch.dict('os.environ',{'GITHUB_REPOSITORY':p['repository']}):
            a=Path(d)/'a.png';b=Path(d)/'b.png';q=bp.clip_brand(p)
            background(a,("Tiêu đề", "dễ đọc"),q['speaker'],q['brand'],q['series'],'full')
            outro_card(b,q['brand'])
            im=Image.open(a);self.assertEqual(im.size,(1080,1920));self.assertEqual(im.getpixel((0,0)),(16,16,32))
            with self.assertRaises(ValueError):outro_card(b,'other.example')
            p['palette']['top']='#361020';f.write_text(json.dumps(p));outro_card(a,q['brand'])
            self.assertIsNotNone(ImageChops.difference(Image.open(a),Image.open(b)).getbbox())
if __name__=='__main__':unittest.main()
