"use client";

import "maplibre-gl/dist/maplibre-gl.css";

import type {
  Feature,
  LineString,
  MultiLineString,
} from "geojson";
import type {
  GeoJSONSource,
  Map as MapLibreMap,
  MapMouseEvent,
  Marker as MapLibreMarker,
} from "maplibre-gl";
import { useEffect, useRef, useState } from "react";

import type { Coordinate } from "@/lib/api/types";
import {
  bboxToLngLatBounds,
  expandBBox,
  type BBox,
} from "@/lib/map/bbox";

export interface MapMarker {
  id: string;
  point: Coordinate;
  kind: "origin" | "destination" | "stop";
  label: string;
  draggable?: boolean;
}

export interface MapLine {
  id: string;
  feature: Feature<LineString | MultiLineString>;
  color: string;
  width: number;
  opacity?: number;
  dasharray?: number[];
}

export interface WaywiseMapProps {
  bbox: BBox;
  tileUrl: string;
  attribution: string;
  markers: MapMarker[];
  lines: MapLine[];
  onMapClick: (coordinate: Coordinate) => void;
  onMarkerDragEnd?: (markerId: string, coordinate: Coordinate) => void;
  onMapError?: (message: string) => void;
  ariaLabel?: string;
  testId?: string;
}

type MapLibreModule = typeof import("maplibre-gl");

const MARKER_COLORS: Record<MapMarker["kind"], string> = {
  origin: "#0369a1",
  destination: "#6d28d9",
  stop: "#b45309",
};

function markerElement(marker: MapMarker): HTMLDivElement {
  const element = document.createElement("div");
  element.dataset.markerId = marker.id;
  element.dataset.markerKind = marker.kind;
  element.title = marker.label;
  element.setAttribute("aria-label", marker.label);
  element.style.width = "18px";
  element.style.height = "18px";
  element.style.borderRadius = "9999px";
  element.style.background = MARKER_COLORS[marker.kind];
  element.style.border = "2px solid white";
  element.style.boxShadow = "0 1px 4px rgba(15, 23, 42, 0.45)";
  element.style.cursor = marker.draggable ? "grab" : "pointer";
  return element;
}

/**
 * Thin client-only MapLibre wrapper. The library is dynamically imported in
 * an effect so it is never evaluated during SSR and is split out of the
 * initial route bundle. The component owns map/marker/listener cleanup.
 */
export function WaywiseMap({
  bbox,
  tileUrl,
  attribution,
  markers,
  lines,
  onMapClick,
  onMarkerDragEnd,
  onMapError,
  ariaLabel = "Interactive route map",
  testId = "waywise-map",
}: WaywiseMapProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  const maplibreRef = useRef<MapLibreModule | null>(null);
  const markersRef = useRef<Map<string, MapLibreMarker>>(new Map());
  const lineIdsRef = useRef<Set<string>>(new Set());
  const propsRef = useRef({
    bbox,
    tileUrl,
    attribution,
    onMapClick,
    onMarkerDragEnd,
    onMapError,
  });
  propsRef.current = {
    bbox,
    tileUrl,
    attribution,
    onMapClick,
    onMarkerDragEnd,
    onMapError,
  };
  const [mapReady, setMapReady] = useState(false);

  useEffect(() => {
    let cancelled = false;
    let map: MapLibreMap | null = null;
    let clickHandler: ((event: MapMouseEvent) => void) | null = null;
    let resizeObserver: ResizeObserver | null = null;
    const container = containerRef.current;
    if (!container) return;

    async function init() {
      try {
        const maplibregl = await import("maplibre-gl");
        if (cancelled || !container) return;
        maplibreRef.current = maplibregl;
        const initial = propsRef.current;
        map = new maplibregl.Map({
          container,
          style: {
            version: 8,
            sources: {
              "waywise-raster": {
                type: "raster",
                tiles: [initial.tileUrl],
                tileSize: 256,
                attribution: initial.attribution,
              },
            },
            layers: [
              {
                id: "waywise-raster",
                type: "raster",
                source: "waywise-raster",
              },
            ],
          },
          bounds: bboxToLngLatBounds(initial.bbox),
          fitBoundsOptions: { padding: 32, maxZoom: 18 },
          maxBounds: bboxToLngLatBounds(expandBBox(initial.bbox, 0.2)),
          attributionControl: false,
          dragRotate: false,
          pitchWithRotate: false,
          touchPitch: false,
          renderWorldCopies: false,
        });
        mapRef.current = map;
        map.touchZoomRotate.disableRotation();

        clickHandler = (event: MapMouseEvent) => {
          propsRef.current.onMapClick({
            lat: event.lngLat.lat,
            lon: event.lngLat.lng,
          });
        };
        map.on("click", clickHandler);

        map.once("load", () => {
          if (cancelled) return;
          setMapReady(true);
        });
        map.on("error", () => {
          // Tile/network errors are surfaced by MapLibre's own map state; do
          // not crash the page for a single failed tile request.
        });

        if (typeof ResizeObserver !== "undefined") {
          resizeObserver = new ResizeObserver(() => {
            map?.resize();
          });
          resizeObserver.observe(container);
        }
      } catch {
        if (!cancelled) {
          propsRef.current.onMapError?.(
            "The map could not be loaded in this browser.",
          );
        }
      }
    }

    void init();

    return () => {
      cancelled = true;
      if (resizeObserver) resizeObserver.disconnect();
      const currentMap = mapRef.current;
      if (currentMap) {
        if (clickHandler) currentMap.off("click", clickHandler);
        mapRef.current = null;
      }
      for (const marker of markersRef.current.values()) {
        marker.remove();
      }
      markersRef.current.clear();
      lineIdsRef.current.clear();
      if (currentMap) {
        currentMap.remove();
      }
      map = null;
      maplibreRef.current = null;
      setMapReady(false);
    };
  }, []);

  useEffect(() => {
    const map = mapRef.current;
    if (!mapReady || !map) return;

    const desiredIds = new Set(lines.map((line) => line.id));
    for (const existingId of Array.from(lineIdsRef.current)) {
      if (!desiredIds.has(existingId)) {
        const layerId = `line-layer-${existingId}`;
        const sourceId = `line-source-${existingId}`;
        try {
          if (map.getLayer(layerId)) map.removeLayer(layerId);
          if (map.getSource(sourceId)) map.removeSource(sourceId);
        } catch {
          // Style may be mid-teardown; clearing refs still keeps state sane.
        }
        lineIdsRef.current.delete(existingId);
      }
    }

    for (const line of lines) {
      const sourceId = `line-source-${line.id}`;
      const layerId = `line-layer-${line.id}`;
      const data = line.feature;
      const existing = map.getSource(sourceId) as GeoJSONSource | undefined;
      if (existing) {
        existing.setData(data);
      } else {
        map.addSource(sourceId, {
          type: "geojson",
          data,
        });
      }
      if (!map.getLayer(layerId)) {
        map.addLayer({
          id: layerId,
          type: "line",
          source: sourceId,
          layout: {
            "line-cap": "round",
            "line-join": "round",
          },
          paint: {
            "line-color": line.color,
            "line-width": line.width,
            "line-opacity": line.opacity ?? 1,
            ...(line.dasharray ? { "line-dasharray": line.dasharray } : {}),
          },
        });
      } else {
        map.setPaintProperty(layerId, "line-color", line.color);
        map.setPaintProperty(layerId, "line-width", line.width);
        map.setPaintProperty(layerId, "line-opacity", line.opacity ?? 1);
        if (line.dasharray) {
          map.setPaintProperty(layerId, "line-dasharray", line.dasharray);
        }
      }
      lineIdsRef.current.add(line.id);
    }
  }, [lines, mapReady]);

  useEffect(() => {
    const map = mapRef.current;
    const maplibregl = maplibreRef.current;
    if (!mapReady || !map || !maplibregl) return;

    const desired = new Map(markers.map((marker) => [marker.id, marker]));
    for (const [id, markerInstance] of Array.from(markersRef.current)) {
      if (!desired.has(id)) {
        markerInstance.remove();
        markersRef.current.delete(id);
      }
    }

    for (const marker of markers) {
      const existing = markersRef.current.get(marker.id);
      if (existing) {
        existing.setLngLat([marker.point.lon, marker.point.lat]);
        existing.getElement().title = marker.label;
        continue;
      }
      const element = markerElement(marker);
      const markerInstance = new maplibregl.Marker({
        element,
        draggable: Boolean(marker.draggable),
      })
        .setLngLat([marker.point.lon, marker.point.lat])
        .addTo(map);
      markerInstance.on("dragend", () => {
        const position = markerInstance.getLngLat();
        propsRef.current.onMarkerDragEnd?.(marker.id, {
          lat: position.lat,
          lon: position.lng,
        });
      });
      markersRef.current.set(marker.id, markerInstance);
    }
  }, [markers, mapReady]);

  return (
    <div
      ref={containerRef}
      data-testid={testId}
      role="region"
      aria-label={ariaLabel}
      data-tile-attribution={attribution}
      className="h-full min-h-[280px] w-full"
    />
  );
}
