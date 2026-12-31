import { Navigate, Route, Routes } from 'react-router-dom'
import Container from 'react-bootstrap/Container';
import Search from './components/Search'
import About from './components/About'
import Faq from './components/Faq'
import Privacy from './components/Privacy'
import NotFound from './components/NotFound'
import TakeAction from './components/TakeAction'
import Landlord from './components/Landlord'
import Property from './components/Property'
import Navigationbar from './components/Navigationbar';
import Footer from './components/Footer';
import 'bootstrap/dist/css/bootstrap.min.css';
import './App.css';
import usePageTracking from './usePageTracking.js'

function App() {

  usePageTracking();

  return (
    <>
        <a className="visually-hidden-focusable skip-link" href="#main">Skip to content</a>
        <Navigationbar />
        <Container as="main" id="main" tabIndex={-1}>
        <Routes>
          <Route path="/" element={ <Search />}/>
          <Route path="/about" element={ <About />}/>
          <Route path="/faq" element={ <Faq />}/>
          {/* The ranked list is hidden. To bring it back, import ./components/Top and use <Top /> here. */}
          <Route path="/top" element={ <Navigate to="/" replace />}/>
          <Route path="/action" element={ <TakeAction />}/>
          <Route path="/landlord/:id" element={<Landlord />} />
          <Route path="/property/:id" element={<Property />} />
          <Route path="/privacy" element={ <Privacy />}/>
          <Route path="*" element={ <NotFound />}/>
        </Routes>
        </Container>
        <Footer />
    </>
  );
}

export default App;