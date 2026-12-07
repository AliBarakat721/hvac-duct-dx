"""Layered room detection: existing vector detector, then bounded raster fallback."""
from __future__ import annotations
from collections import Counter
try:
    from .core import Room
except ImportError:  # pragma: no cover - direct-script compatibility
    from core import Room
try:
    from .rooms import detect_rooms_auto
except ImportError:  # pragma: no cover - direct-script compatibility
    from rooms import detect_rooms_auto

class FallbackRoomDetector:
    def __init__(self, drawing, min_area=2.0, door_gap_m=1.1,
                 max_raster_dimension=2400, max_pixels=6_000_000, use_ai=True):
        self.drawing = drawing
        self.min_area = max(float(min_area), 0.0)
        self.door_gap_m = max(float(door_gap_m), 0.0)
        self.max_raster_dimension = max(256, int(max_raster_dimension))
        self.max_pixels = max(256 * 256, int(max_pixels))
        self.last_report = {}
        self.use_ai = bool(use_ai)

    def detect(self):
        # 1. Vector (Algorithmic)
        rooms = detect_rooms_auto(
            self.drawing,
            gap=self.door_gap_m / self._scale(),
            min_area=self.min_area,
        )
        vector_report = dict(getattr(detect_rooms_auto, "last_report", {}) or {})
        
        if rooms:
            self.last_report = {**vector_report, "fallback": "not needed"}
            detect_rooms_auto.last_report = self.last_report
            return rooms

        # 2. Raster (Image processing) & 3. AI (YOLOv8)
        # First filter the lines to keep only wall outlines
        wall_segments = self._get_wall_segments()
        
        if not wall_segments:
            self.last_report = {**vector_report, "fallback": "failed - no wall lines found"}
            return []

        raster_rooms, raster_report = self._raster_fallback(wall_segments)
        ai_rooms, ai_report = (self._ai_segmentation_fallback(wall_segments)
                               if not raster_rooms and self.use_ai else ([], {"ai_attempted": False}))
        
        result = raster_rooms or ai_rooms
        self.last_report = {**vector_report, **raster_report, **ai_report,
                           "method": ("Raster connected components" if raster_rooms else
                                      "YOLOv8-seg fallback" if ai_rooms else "none"),
                           "accepted": len(result)}
        detect_rooms_auto.last_report = self.last_report
        return result

    def _get_wall_segments(self):
        """Extract wall lines only, excluding furniture, ducts, and hatches."""
        scale = self._scale()
        segments = []
        
        # Terms to exclude
        exclude_keywords = ["win", "dr", "fix", "eqp", "dim", "text", "hvac", "duct", "furn", "table", "steel", "lift"]
        
        for item in getattr(self.drawing, "polylines", []):
            lname = item.layer.lower()
            
            # 1. Exclude HATCH entities entirely (they fill rooms and break flood fill)
            if getattr(item, "source", "") == "HATCH":
                continue
                
            # 2. Exclude problematic layers
            if any(k in lname for k in exclude_keywords):
                continue
                
            pts = []
            for point in getattr(item, "points", []):
                try: pts.append((float(point[0])*scale, float(point[1])*scale))
                except (TypeError, ValueError, IndexError): pass
            
            if len(pts) < 2: continue
            if getattr(item, "closed", False) and pts[0] != pts[-1]: pts.append(pts[0])
            
            for a,b in zip(pts,pts[1:]):
                if a != b:
                    segments.append((a,b))
                    
        return segments
    def _ai_segmentation_fallback(self, segments):
        report = {"ai_attempted": True, "ai_reason": ""}
        try:
            import cv2
            import numpy as np
            from ultralytics import YOLO
            from shapely.geometry import Polygon, Point
        except ImportError as exc:
            report["ai_reason"] = f"AI dependencies unavailable: {exc}"
            return [], report
            
        if not segments:
            report["ai_reason"] = "No wall linework"
            return [], report
            
        xs=[p[0] for seg in segments for p in seg]; ys=[p[1] for seg in segments for p in seg]
        minx,maxx,miny,maxy=min(xs),max(xs),min(ys),max(ys)
        sx,sy=max(maxx-minx,.01),max(maxy-miny,.01)
        ppm=max(.5,min(80.,1800/max(sx,sy),(4_000_000/(sx*sy))**.5))
        w,h=max(8,int(sx*ppm)+5),max(8,int(sy*ppm)+5)
        image=np.full((h,w,3),255,dtype=np.uint8)
        
        def pixel(pt): return int((pt[0]-minx)*ppm)+2,int((maxy-pt[1])*ppm)+2
        for a,b in segments: cv2.line(image,pixel(a),pixel(b),(0,0,0),max(1,int(.025*ppm)))
        
        try:
            model=YOLO("mudasir13cs/floorcad-yolov8n-seg")
            results=model.predict(image,conf=.2,imgsz=1024,verbose=False)
            if not results or results[0].masks is None:
                report["ai_reason"]="No segmentation masks"; return [],report
                
            wall=np.zeros((h,w),dtype=np.uint8)
            for mask,cls in zip(results[0].masks.data.cpu().numpy(),results[0].boxes.cls.cpu().numpy()):
                if "wall" not in str(model.names[int(cls)]).lower(): continue
                mask=cv2.resize(mask,(w,h),interpolation=cv2.INTER_NEAREST)
                wall |= (mask>.5).astype(np.uint8)*255
                
            if not wall.any():
                report["ai_reason"]="No wall masks detected"; return [],report
            wall=cv2.dilate(wall,np.ones((3,3),np.uint8),iterations=1)
            
            n,labels,stats,_=cv2.connectedComponentsWithStats(cv2.bitwise_not(wall),connectivity=4)
            rooms=[]
            for lab in range(1,n):
                x,y,rw,rh,area=map(int,stats[lab])
                if x<=1 or y<=1 or x+rw>=w-1 or y+rh>=h-1 or area/(ppm*ppm)<self.min_area: continue
                mask=(labels[y:y+rh,x:x+rw]==lab).astype(np.uint8)*255
                contours,_=cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
                if not contours: continue
                contour=max(contours,key=cv2.contourArea)
                coords=[(minx+(int(q[0][0])+x-2)/ppm,maxy-(int(q[0][1])+y-2)/ppm) for q in contour]
                poly=Polygon(coords)
                if not poly.is_valid: poly=poly.buffer(0)
                if poly.is_empty or poly.geom_type!="Polygon" or poly.area<self.min_area: continue
                
                name=""
                for t in getattr(self.drawing,"texts",[]):
                    txt=str(getattr(t,"text","")).strip()
                    if txt and poly.contains(Point(float(t.x)*self._scale(),float(t.y)*self._scale())):
                        name=txt; break
                        
                pts_out=[(float(px/self._scale()),float(py/self._scale())) for px,py in list(poly.exterior.coords)[:-1]]
                holes=[[(float(px/self._scale()),float(py/self._scale())) for px,py in list(ring.coords)[:-1]] for ring in poly.interiors]
                rooms.append(Room(points=pts_out,name=name,source="AI-YOLOv8-seg",holes=holes))
                
            rooms.sort(key=lambda r:(-max((p[1] for p in r.points),default=0),min((p[0] for p in r.points),default=0)))
            for i,r in enumerate(rooms,1):
                if not r.name:r.name=f"Room {i}"
            report["ai_reason"]="AI segmentation completed"
            return rooms,report
        except Exception as exc:
            report["ai_reason"]=f"AI fallback failed: {exc}"
            return [],report

    def _scale(self):
        try: scale = float(getattr(self.drawing, "unit_scale", 1.0) or 1.0)
        except (TypeError, ValueError): scale = 1.0
        return scale if scale > 0 else 1.0

    def _raster_fallback(self, segments):
        report = {"raster_attempted": True, "raster_reason": "", "raster_resolution_px_per_m": 0}
        try:
            import cv2
            import numpy as np
            from shapely.geometry import Point, Polygon
        except ImportError as exc:
            report["raster_reason"] = f"Optional raster dependencies unavailable: {exc}"
            return [], report

        scale = self._scale()
        if not segments:
            report["raster_reason"] = "No usable linework"
            return [], report

        xs = [p[0] for seg in segments for p in seg]
        ys = [p[1] for seg in segments for p in seg]
        minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)
        span_x, span_y = max(maxx - minx, 0.01), max(maxy - miny, 0.01)
        
        ppm = min(100.0, self.max_raster_dimension / max(span_x, span_y))
        ppm = min(ppm, (self.max_pixels / (span_x * span_y)) ** 0.5)
        ppm = max(ppm, 1.0)
        width = max(8, int(round(span_x * ppm)) + 5)
        height = max(8, int(round(span_y * ppm)) + 5)
        if width * height > self.max_pixels:
            factor = (self.max_pixels / (width * height)) ** 0.5
            ppm *= factor
            width = max(8, int(round(span_x * ppm)) + 5)
            height = max(8, int(round(span_y * ppm)) + 5)
            
        report["raster_resolution_px_per_m"] = ppm
        report["raster_size"] = (width, height)

        image = np.full((height, width), 255, dtype=np.uint8)
        def pixel(pt):
            return (int(round((pt[0] - minx) * ppm)) + 2,
                    int(round((maxy - pt[1]) * ppm)) + 2)
                    
        thickness = max(1, min(5, int(round(0.025 * ppm))))
        for a, b in segments:
            cv2.line(image, pixel(a), pixel(b), 0, thickness, lineType=cv2.LINE_8)

        count, labels, stats, _ = cv2.connectedComponentsWithStats(
            image, connectivity=4, ltype=cv2.CV_32S)
        rooms = []
        for label in range(1, count):
            x, y, w, h, area_px = [int(v) for v in stats[label]]
            if x <= 1 or y <= 1 or x + w >= width - 1 or y + h >= height - 1:
                continue
            area_m2 = area_px / (ppm * ppm)
            if area_m2 < self.min_area:
                continue
                
            mask = (labels[y:y+h, x:x+w] == label).astype("uint8") * 255
            contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            if not contours:
                continue
                
            contour = max(contours, key=cv2.contourArea)
            if len(contour) < 3:
                continue
                
            coords = []
            for entry in contour[:, 0, :]:
                px, py = int(entry[0]) + x, int(entry[1]) + y
                coords.append((minx + (px - 2) / ppm, maxy - (py - 2) / ppm))
                
            try:
                poly = Polygon(coords)
                if not poly.is_valid:
                    poly = poly.buffer(0)
                if poly.is_empty or poly.geom_type != "Polygon" or poly.area < self.min_area:
                    continue
                    
                perimeter = poly.length
                compactness = 4.0 * 3.141592653589793 * poly.area / max(perimeter * perimeter, 1e-12)
                if compactness < 0.015:
                    continue
                    
                points = [(float(px / scale), float(py / scale)) for px, py in list(poly.exterior.coords)[:-1]]
                name = ""
                for text in getattr(self.drawing, "texts", []):
                    label_text = str(getattr(text, "text", "")).strip()
                    if not label_text:
                        continue
                    tp = Point(float(text.x) * scale, float(text.y) * scale)
                    if poly.contains(tp):
                        name = label_text
                        break
                        
                rooms.append(Room(points=points, name=name, source="Raster connected components",
                                 holes=[[(float(px / scale), float(py / scale))
                                         for px, py in list(ring.coords)[:-1]]
                                        for ring in poly.interiors]))
            except (ValueError, TypeError):
                continue

        rooms.sort(key=lambda room: (-max((p[1] for p in room.points), default=0),
                                     min((p[0] for p in room.points), default=0)))
        for index, room in enumerate(rooms, 1):
            if not room.name:
                room.name = f"Room {index}"
                
        report["raster_components"] = count - 1
        report["raster_rejected"] = dict(Counter())
        report["raster_reason"] = "Raster fallback completed"
        return rooms, report
