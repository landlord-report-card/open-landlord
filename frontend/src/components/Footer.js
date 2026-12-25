import React, { useEffect, useState } from 'react';
import axios from 'axios';
import {
  MDBFooter,
  MDBContainer,
  MDBRow
} from 'mdb-react-ui-kit';


const DATASET_LABELS = { evictions: 'Evictions', code_cases: 'Code cases' };

function formatDay(iso) {
  return new Date(iso).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
}

export default function Footer() {
  const [datasets, setDatasets] = useState({});

  useEffect(() => {
    axios.get('/api/status')
      .then((response) => setDatasets(response.data.datasets || {}))
      .catch(() => setDatasets({}));
  }, []);

  const updated = Object.keys(DATASET_LABELS)
    .filter((key) => datasets[key] && datasets[key].loaded_at)
    .map((key) => DATASET_LABELS[key] + ' updated ' + formatDay(datasets[key].loaded_at));

  return (
    <>
    <MDBFooter bgColor='light' className='text-center text-lg-left'>

      <MDBContainer className='disclaimer-box'>
        <MDBRow>
            <p><br/>
                  Property, permit, and code case data come from the City of Albany. Eviction filings come from Albany City Court calendars.
                  To report an error on this site, email <a className='text-dark' href='mailto:info@albanylandlord.com'>info@albanylandlord.com</a>.
                  The Albany Landlord Report Card is not affiliated with or endorsed by the City of Albany or the court.
                  This data is provided for informational purposes, as a public resource for general information.
                  You should not rely on this information for any business, legal, or other decision. 
                  The Albany Landlord Report Card is not responsible for and disclaims responsibility for any losses or damages, directly or otherwise, which may result from the use of this data. 
            </p>
            {updated.length > 0 && <p className='data-updated'>{updated.join(' · ')}</p>}
        </MDBRow>
      </MDBContainer>

      <div className='text-center disclaimer-box' style={{ backgroundColor: 'rgba(0, 0, 0, 0.2)' }}>
        &copy; {new Date().getFullYear()} Copyright:{' '}
        <a className='text-dark' href='https://www.albanylandlord.com/'>
          Albany Landlord Report Card, Inc. 
        </a>
        &nbsp;All rights reserved.
        {' '}<a className='text-dark' href='/faq'>Questions and answers</a>
        {' · '}<a className='text-dark' href='/privacy'>Privacy</a>
      </div>
    </MDBFooter>
    </>
  );
}
