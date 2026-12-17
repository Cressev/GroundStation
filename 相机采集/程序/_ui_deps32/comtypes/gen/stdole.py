from enum import IntFlag

import comtypes.gen._00020430_0000_0000_C000_000000000046_0_2_0 as __wrapper_module__
from comtypes.gen._00020430_0000_0000_C000_000000000046_0_2_0 import (
    Default, OLE_XPOS_HIMETRIC, COMMETHOD, VgaColor, FontEvents,
    OLE_YSIZE_HIMETRIC, typelib_path, FONTSIZE, IFontDisp, _lcid,
    dispid, FONTNAME, OLE_YPOS_HIMETRIC, OLE_YSIZE_PIXELS, IPicture,
    OLE_XSIZE_PIXELS, BSTR, Checked, Gray, CoClass, HRESULT,
    StdPicture, FONTUNDERSCORE, OLE_ENABLEDEFAULTBOOL, IUnknown,
    IPictureDisp, _check_version, DISPPARAMS, Picture, Library,
    OLE_XSIZE_HIMETRIC, Color, OLE_OPTEXCLUSIVE, OLE_YSIZE_CONTAINER,
    FONTBOLD, IDispatch, OLE_XPOS_PIXELS, OLE_XPOS_CONTAINER,
    FONTITALIC, OLE_YPOS_CONTAINER, IEnumVARIANT, Monochrome,
    OLE_COLOR, FONTSTRIKETHROUGH, Unchecked, IFontEventsDisp,
    OLE_XSIZE_CONTAINER, OLE_CANCELBOOL, DISPPROPERTY,
    OLE_YPOS_PIXELS, Font, DISPMETHOD, StdFont, IFont, VARIANT_BOOL,
    EXCEPINFO, GUID, OLE_HANDLE
)


class OLE_TRISTATE(IntFlag):
    Unchecked = 0
    Checked = 1
    Gray = 2


class LoadPictureConstants(IntFlag):
    Default = 0
    Monochrome = 1
    VgaColor = 2
    Color = 4


__all__ = [
    'Default', 'OLE_XPOS_HIMETRIC', 'IPictureDisp', 'Picture',
    'Library', 'OLE_XSIZE_HIMETRIC', 'Color', 'OLE_OPTEXCLUSIVE',
    'VgaColor', 'OLE_YSIZE_CONTAINER', 'FONTBOLD', 'FontEvents',
    'OLE_XPOS_PIXELS', 'OLE_YSIZE_HIMETRIC', 'typelib_path',
    'FONTSIZE', 'OLE_XPOS_CONTAINER', 'FONTITALIC',
    'OLE_YPOS_CONTAINER', 'IFontDisp', 'Monochrome', 'OLE_COLOR',
    'FONTSTRIKETHROUGH', 'Unchecked', 'FONTNAME', 'OLE_YPOS_HIMETRIC',
    'OLE_TRISTATE', 'IFontEventsDisp', 'OLE_XSIZE_CONTAINER',
    'OLE_YSIZE_PIXELS', 'OLE_CANCELBOOL', 'IPicture', 'Font',
    'OLE_YPOS_PIXELS', 'LoadPictureConstants', 'OLE_XSIZE_PIXELS',
    'Checked', 'Gray', 'StdFont', 'IFont', 'StdPicture',
    'FONTUNDERSCORE', 'OLE_ENABLEDEFAULTBOOL', 'OLE_HANDLE'
]

