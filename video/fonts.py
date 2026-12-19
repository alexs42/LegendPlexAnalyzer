"""Decode the application's Latin variable WOFF2 face with system Brotli."""
import sys,types,ctypes as c
from pathlib import Path
class Decompressor:
    def process(self,data,output_buffer_limit):
        out=c.create_string_buffer(output_buffer_limit)
        size=c.c_size_t(len(out))
        ok=c.CDLL('libbrotlidec.so.1').BrotliDecoderDecompress(c.c_size_t(len(data)),data,c.byref(size),out)
        assert ok==1
        return out.raw[:size.value]
    def is_finished(self):return True
sys.modules['brotli']=types.SimpleNamespace(Decompressor=Decompressor)
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont
font=TTFont('../snap18/legendplex_analyzer/web/fonts/ibm-plex-sans-latin-wdth-normal.woff2')
font.flavor=None
for weight in [400,500,600,700]:
    instantiateVariableFont(font,dict(wght=weight,wdth=100)).save('work/plex%d.ttf'%weight)
