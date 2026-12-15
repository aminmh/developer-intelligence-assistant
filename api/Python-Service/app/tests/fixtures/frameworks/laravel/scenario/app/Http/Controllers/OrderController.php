<?php

namespace App\Http\Controllers;

use Illuminate\Http\Request;
use Illuminate\Support\Facades\Gate;

class OrderController extends Controller
{
    public function index()
    {
        // Read outside config/: returns null once configuration is cached (a config risk).
        $perPage = env('ORDERS_PER_PAGE', 20);

        return view('orders.index', ['perPage' => $perPage]);
    }

    public function store(Request $request)
    {
        return redirect()->route('orders.index')->with('status', __('orders.created', ['id' => 1]));
    }

    public function destroy(string $order)
    {
        Gate::authorize('delete-order');

        return redirect()->route('orders.index');
    }
}
