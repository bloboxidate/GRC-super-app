import { useSearchParams } from "react-router-dom";
import TypeCards from "../components/TypeCards";
import { FORMS } from "../forms";

export default function NewRequest() {
  const [params] = useSearchParams();
  const selected = params.get("type");
  const Form = selected ? FORMS[selected] : undefined;

  return (
    <main className="container">
      {Form ? (
        <Form />
      ) : (
        <>
          <div className="page-intro">
            <h2>New request</h2>
            <p>Choose what you need.</p>
          </div>
          <TypeCards />
        </>
      )}
    </main>
  );
}
