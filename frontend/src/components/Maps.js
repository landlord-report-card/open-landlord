import React from 'react'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import { MapContainer, TileLayer, Popup, Marker, useMap } from 'react-leaflet'
import { streetAddress } from '../address';
import icon from 'leaflet/dist/images/marker-icon.png';
import iconShadow from 'leaflet/dist/images/marker-shadow.png';

// Without the anchor, the pin's top left corner marks the spot instead of its tip.
L.Marker.prototype.options.icon = L.icon({
    iconUrl: icon,
    shadowUrl: iconShadow,
    iconSize: [25, 41],
    iconAnchor: [12, 41],
    popupAnchor: [1, -34],
    shadowSize: [41, 41],
});


function MapMarkers({ properties }) {
    return (
      <>
        {properties.map(({latitude, longitude, id, address}) => (
            // The property list beside the map has the same links, so the pins stay out of the Tab order.
            <Marker key={id} alt={streetAddress(address)} keyboard={false} position={[
                latitude, 
                longitude
            ]}
            >
            <Popup>
                <a href={"/property/" + id}>{streetAddress(address)}</a>
            </Popup>
          </Marker>
          ))}
      </>

    )

}

// Moves the map so every pin shows. The pins can arrive after the map does.
function ShowAllPins({ properties }) {
    const map = useMap();
    const positions = JSON.stringify(properties.map(({latitude, longitude}) => [latitude, longitude]));
    React.useEffect(() => {
        const pins = JSON.parse(positions);
        if (!pins.length) return;
        // A pin stands above its point, so it needs more room at the top.
        map.fitBounds(pins, { paddingTopLeft: [20, 50], paddingBottomRight: [20, 20], maxZoom: 15, animate: false });
    }, [map, positions]);
    return null;
}

// The map takes keyboard focus so the arrow keys can move it, so a screen reader needs a name for it.
function MapName() {
    const map = useMap();
    React.useEffect(() => {
        map.getContainer().setAttribute("role", "region");
        map.getContainer().setAttribute("aria-label", "Map");
    }, [map]);
    return null;
}

export function MapWidget(props) {
    const onMap = props.properties.filter(v => v.latitude !== null);
    return (
        <MapContainer center={[42.6526, -73.7762]} zoom={13} scrollWheelZoom={false}>
          <TileLayer
            attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
            url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
          />
          <MapName />
          <MapMarkers properties={onMap}/>
          <ShowAllPins properties={onMap}/>
        </MapContainer>
    );
  }
