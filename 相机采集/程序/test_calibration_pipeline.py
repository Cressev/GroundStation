import importlib.util
import sys
from pathlib import Path
import tempfile, time, threading, unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent.parent/'标定依赖'))
import monocular_calibration as m
import numpy as np

class PipelineTests(unittest.TestCase):
 def test_queue_bound_and_snapshot_pixels(self):
  gate=threading.Event();entered=threading.Event();original=m.write_image
  def slow(path,image): entered.set();gate.wait(2);original(path,image)
  with tempfile.TemporaryDirectory() as d, patch.object(m,'write_image',side_effect=slow):
   writer=m.PhotoWriter(d,workers=1,capacity=1);a=np.arange(48,dtype=np.uint8).reshape(4,4,3)
   try:
    self.assertTrue(writer.submit(a));self.assertTrue(entered.wait(1));self.assertTrue(writer.submit(a));self.assertFalse(writer.submit(a));a[:]=0
   finally:gate.set();writer.close()
   self.assertEqual(writer.completed,2);self.assertFalse(writer.errors)
   np.testing.assert_array_equal(m.read_image(sorted(writer.paths)[0]),np.arange(48,dtype=np.uint8).reshape(4,4,3))
   self.assertFalse(list(Path(d).glob('*.writing.png')))
 def test_disk_failure_reported(self):
  with tempfile.TemporaryDirectory() as d,patch.object(m,'write_image',side_effect=OSError('disk full')):
   writer=m.PhotoWriter(d);writer.submit(np.zeros((4,4,3),np.uint8));writer.close()
   self.assertEqual(writer.completed,1);self.assertEqual(len(writer.errors),1);self.assertFalse(writer.paths)
 def test_enter_waits_for_pending_save(self):
  class Camera:
   def poll_frame(self): return None
  with tempfile.TemporaryDirectory() as d,patch.object(m,'BASE_DIR',Path(d)),patch.object(m.cv2,'namedWindow'),patch.object(m.cv2,'destroyWindow'),patch.object(m.cv2,'getWindowProperty',return_value=1),patch.object(m,'show_image'):
   keys=iter([ord('s'),13])
   def key(delay):time.sleep(.002);return next(keys,255)
   with patch.object(m.cv2,'waitKey',side_effect=key):
    paths=m.capture_images(Camera(),np.ones((10,10,3),np.uint8))
   self.assertEqual(len(paths),1);self.assertTrue(paths[0].exists())
if __name__=='__main__': unittest.main()
