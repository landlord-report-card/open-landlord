import { MapContainer, TileLayer, Popup, Marker } from 'react-leaflet'
import { streetAddress } from '../address';


function MapMarkers(props) {
    const withoutNullLat = props.properties.filter(v => v.latitude !== null);
    return (
      <>
        {withoutNullLat.map(({latitude, longitude, id, address}) => (
            <Marker key={id} position={[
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

export function MapWidget(props) {
    return (
        <MapContainer center={[42.6526, -73.7762]} zoom={13} scrollWheelZoom={false}>
          <TileLayer
            attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
            url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
          />
          <MapMarkers properties={props.properties}/>
        </MapContainer>
    );
  }